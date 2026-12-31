"""Exercise the login/rollback code with a tiny release. Never change a real LaunchAgent."""
from pathlib import Path
import hashlib,io,json,os,plistlib,subprocess,sys,tarfile,tempfile,unittest
from activate import RECEIVER

# These tests start the launcher in login mode. It must not use this Mac's real speaker.
os.environ['ZIGGY_STATUS_VOICE']='0'


class SwitchTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home=Path(self.temp.name).resolve()
        self.original=self.home/'Library/Application Support/Ziggy'
        self.agent=self.home/'Library/LaunchAgents/local.ziggy.hands-free.plist'
        self.agent.parent.mkdir(parents=True)
        (self.original/'vlm/data').mkdir(parents=True)
        (self.original/'installed').touch()
        for name in ('care-profile.json','companion.json'):
            (self.original/'vlm/data'/name).write_text('unchanged')
        self.job=dict(Label='local.ziggy.hands-free',KeepAlive=True,RunAtLoad=True,
                      ProgramArguments=[str(self.original/'vlm/.venv/bin/python'),'-B','-s',str(self.original/'hands_free/start.py')])
        self.base=plistlib.dumps(self.job)
        self.agent.write_bytes(self.base)
        self.version='01234567890123'

    def package(self,program=b'program',corrupt=False):
        items={'vlm/.venv/bin/python':b'example','official/run.py':program}
        hashes={name:hashlib.sha256(blob).hexdigest() for name,blob in items.items()}
        self.version=hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()[:14]
        items['official/login.json']=json.dumps(dict(version=self.version,files=hashes)).encode()
        if corrupt:
            items['official/run.py']=b'corrupt'
        out=io.BytesIO()
        with tarfile.open(fileobj=out,mode='w') as archive:
            for name,blob in items.items():
                item=tarfile.TarInfo(name)
                item.size=len(blob)
                item.mode=0o700
                archive.addfile(item,io.BytesIO(blob))
        return out.getvalue()

    def call(self,action,data=b'',ok=True):
        proc=subprocess.run([sys.executable,'-IB','-c',RECEIVER,action,self.version,self.home],
                            input=data,capture_output=True)
        self.assertEqual(proc.returncode==0,ok,proc.stderr[-520:])
        return proc.stdout

    def test_login_restore(self):
        self.assertIn(b'REACHY_LOGIN_READY',self.call('enable', self.package()))
        new=plistlib.loads(self.agent.read_bytes())
        self.assertTrue(new['RunAtLoad'] and new['KeepAlive'])
        self.assertEqual(new['ProgramArguments'][-1],'--login')
        self.assertIn(b'Reachy local',self.call('status'))
        self.call('enable',self.package())
        self.call('restore')
        self.assertEqual(self.agent.read_bytes(),self.base)
        self.assertEqual((self.original/'vlm/data/care-profile.json').read_text(),'unchanged')

    def test_update_uses_clean_runtime_and_keeps_both_backups(self):
        self.call('enable',self.package())
        previous=self.agent.read_bytes()
        old=Path(plistlib.loads(self.agent.read_bytes())['WorkingDirectory'])
        (old/'vlm/private-runtime-marker').write_text('installed')
        self.assertIn(b'REACHY_LOGIN_READY',self.call('update',self.package(b'replacement')))
        current=Path(plistlib.loads(self.agent.read_bytes())['WorkingDirectory'])
        self.assertEqual(current.name,self.version)
        self.assertFalse((current/'vlm/private-runtime-marker').exists())
        self.assertEqual((old/'vlm/private-runtime-marker').read_text(),'installed')
        self.assertEqual((current/'official/run.py').read_bytes(),b'replacement')
        self.assertEqual((old/'official/run.py').read_bytes(),b'program')
        self.assertEqual((old.parent/('startup-before-'+self.version+'.plist')).read_bytes(),previous)
        self.assertEqual((self.original/'vlm/data/care-profile.json').read_text(),'unchanged')
        self.assertEqual((self.original/'vlm/data/companion.json').read_text(),'unchanged')
        self.call('restore')
        self.assertEqual(self.agent.read_bytes(),self.base)

    def test_damaged_update_never_selects_or_caches_the_bad_release(self):
        self.call('enable',self.package())
        previous=self.agent.read_bytes()
        old=Path(plistlib.loads(previous)['WorkingDirectory'])
        self.call('update',self.package(b'next',corrupt=True),ok=False)
        self.assertEqual(self.agent.read_bytes(),previous)
        self.assertFalse((old.parent/self.version).exists())

    def test_login_payload_pins_trial_models_and_includes_voice_reminders(self):
        import bundle
        files,settings,_,manifest=bundle.payload()
        self.assertEqual(json.loads(settings['official/.runtime/model-choice.json']),
                         dict(vision='gemma12',conversation='gemma12',recognizer='whisper'))
        self.assertEqual(set(manifest['files']),set(files)|set(settings))
        for name in ('official/onboard.py','official/front_clearance.py','official/voice_commands.py',
                     'official/reminder_changes.py','official/speech_options.py','vlm/care_profile.py',
                     'vlm/reminder_schedule.py','vlm/app.py','vlm/cosmos_safety.py','vlm/asr-model.json'):
            self.assertIn(name,files)
        self.assertFalse(any('/data/' in name or 'voice-rest' in name for name in manifest['files']))

    def test_install_commands_ship_the_onboard_controller(self):
        from unittest.mock import patch
        import activate
        (self.home/self.version).mkdir()
        with patch('bundle.KIT',self.home), patch.object(activate.pwd,'getpwnam') as account:
            account.return_value.pw_dir='/Users/ziggy'
            full=activate.command('enable',self.version)
            update=activate.command('update',self.version)
        self.assertIn('official vlm |',full)
        self.assertIn('official vlm |',update)
        for private in ('care-profile.json','gemini-config.json','vlm/data/', 'yunet'):
            self.assertNotIn(private,update)

    def test_failed_transfer_preserves_login(self):
        self.call('enable',b'incomplete',False)
        self.assertEqual(self.agent.read_bytes(),self.base)

    def test_unrecognized_job_is_preserved(self):
        self.job['ProgramArguments'][-1]='different'
        self.agent.write_bytes(plistlib.dumps(self.job))
        self.call('enable',self.package(),False)
        self.assertEqual(self.agent.read_bytes(),plistlib.dumps(self.job))

class HandoffTest(unittest.TestCase):
    def test_manual_session_waits_for_phone_to_release_the_robot(self):
        from unittest.mock import patch
        import run
        with (tempfile.TemporaryDirectory() as d,
              patch.object(run, 'LOCAL', Path(d)),
              patch.object(run, 'run', side_effect=[run.DeviceInUse('test'), None]) as start,
              patch.object(run, 'robot_available', side_effect=[False,True]) as ready,
              patch.object(run, 'stop') as stop, patch.object(run, 'mark'),
              patch.object(run.signal, 'signal'), patch.object(sys, 'argv', ['run.py'])):
            stop.wait.return_value=False
            stop.is_set.return_value=False
            run.main()
            self.assertEqual(start.call_count,2)
            self.assertEqual(ready.call_count,2)

    def test_short_phone_handoff_keeps_mic_and_video_preferences(self):
        from unittest.mock import patch
        import run
        action=dict(kind='handoff', muted=True, paused=True)
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(run, 'LOCAL', Path(folder)), patch.dict(run.os.environ),
              patch.object(run, 'run', side_effect=[action, None]) as start,
              patch.object(run, 'robot_available',side_effect=[False,True]) as ready,
              patch.object(run,'mark'), patch.object(run,'stop') as stop,
              patch.object(run.signal,'signal'), patch.object(sys,'argv',['run.py'])):
            stop.wait.return_value=stop.is_set.return_value=False
            run.main()
            self.assertEqual(start.call_count,2)
            self.assertEqual(ready.call_count,2)
            self.assertEqual(run.os.environ['NATIVE_ZIGGY_PAUSED'],'1')
            self.assertEqual(run.os.environ['NATIVE_ZIGGY_START_MUTED'],'1')

    def test_stop_during_phone_use_does_not_reacquire_the_robot(self):
        from unittest.mock import patch
        import run
        with (tempfile.TemporaryDirectory() as d,
              patch.object(run, 'LOCAL', Path(d)),
              patch.object(run, 'run', side_effect=run.DeviceInUse('test')) as start,
              patch.object(run, 'robot_available') as ready,
              patch.object(run, 'stop') as stop, patch.object(run, 'mark'),
              patch.object(run.signal, 'signal'), patch.object(sys, 'argv', ['run.py'])):
            stop.wait.return_value=True
            stop.is_set.side_effect=[False, True]
            run.main()
            start.assert_called_once()
            ready.assert_not_called()


class FallbackTest(unittest.TestCase):
    """What the launcher starts next after a session fails. No process is started."""
    def launch(self, saved, sessions):
        from unittest.mock import MagicMock, patch
        import run
        started=[]
        steps=iter(sessions)
        def session(*_):
            started.append((run.os.environ['ZIGGY_VISION'],run.os.environ['ZIGGY_RECOGNIZER'],
                            run.STAND_IN in run.os.environ))
            run.greeted.clear()
            outcome=next(steps)
            if outcome in ('crash after greeting','ends'):
                run.remember_working_selection()
                run.greeted.set()
            if outcome=='ends':
                return None
            raise RuntimeError('An app exited')
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(run,'LOCAL',Path(folder)), patch.dict(run.os.environ),
              patch.object(run.controls,'saved',return_value=dict(saved)),
              patch.object(run.controls,'save') as save,
              patch.object(run.recovery,'Desktop',MagicMock()), patch.object(run.recovery,'restore_choices'),
              patch.object(run,'run',side_effect=session), patch.object(run,'mark') as mark,
              patch.object(run,'stop') as stop, patch.object(run.signal,'signal'),
              patch.object(sys,'argv',['run.py','--login'])):
            run.os.environ.pop(run.STAND_IN,None)
            stop.wait.return_value=stop.is_set.return_value=False
            run.main()
            run.greeted.clear()
            return started,[call.args[1] for call in save.call_args_list],[call.args[0] for call in mark.call_args_list]

    def test_crash_after_a_healthy_start_keeps_the_chosen_recognizer(self):
        hindi=dict(vision='gemma12',conversation='gemma12',recognizer='whisper')
        started,saved,marks=self.launch(hindi,['crash after greeting','crash after greeting','ends'])
        self.assertEqual(started,[('gemma12','whisper',False)]*3)
        self.assertTrue(all(choice['recognizer']=='whisper' for choice in saved))
        self.assertNotIn('model unavailable, restoring Gemma',marks)
        self.assertEqual(marks.count('waiting to retry'),2)

    def test_alternate_model_that_cannot_start_falls_back_and_keeps_the_recognizer(self):
        chosen=dict(vision='cosmos',conversation='gemma12',recognizer='whisper')
        started,saved,marks=self.launch(chosen,['never greets','ends'])
        self.assertEqual(started,[('cosmos','whisper',False),('gemma12','whisper',False)])
        self.assertEqual([(c['vision'],c['recognizer']) for c in saved],[('gemma12','whisper')])
        self.assertIn('model unavailable, restoring Gemma',marks)

    def test_recognizer_that_cannot_start_gets_a_stand_in_that_is_never_saved(self):
        chosen=dict(vision='cosmos',conversation='gemma12',recognizer='whisper')
        started,saved,marks=self.launch(
            chosen,['never greets','never greets','crash after greeting','ends'])
        self.assertEqual(started,[('cosmos','whisper',False),('gemma12','whisper',False),
                                  ('gemma12','parakeet',True),
                                  # The stand-in ran one session. The chosen recognizer is tried again.
                                  ('gemma12','whisper',False)])
        self.assertIn('speech recognizer unavailable, using Parakeet for now',marks)
        self.assertEqual([c['recognizer'] for c in saved],['whisper'])

    def test_default_selection_has_nothing_to_fall_back_to(self):
        import session_controls as controls
        started,saved,marks=self.launch(controls.DEFAULT,['never greets','never greets','ends'])
        self.assertEqual(started,[('gemma12','parakeet',False)]*3)
        self.assertEqual(marks.count('waiting to retry'),2)


class ShippedFilesTest(unittest.TestCase):
    # These helpers are loaded only by the developer check scripts, which are not installed.
    DEVELOPER_ONLY={'native_motion'}

    def test_every_module_an_installed_file_imports_is_installed_too(self):
        import ast
        import bundle
        here=Path(bundle.__file__).resolve().parent
        shipped=set(bundle.FILES)
        local={f.stem for f in here.glob('*.py') if not f.name.startswith('test_')}
        missing=set()
        for name in sorted(shipped):
            if not name.endswith('.py'):continue
            for node in ast.walk(ast.parse((here/name).read_text())):
                if isinstance(node,ast.Import):wanted=[item.name for item in node.names]
                elif isinstance(node,ast.ImportFrom) and node.module and not node.level:wanted=[node.module]
                else:continue
                for module in wanted:
                    module=module.split('.')[0]
                    if module in local and module+'.py' not in shipped and module not in self.DEVELOPER_ONLY:
                        missing.add((name,module+'.py'))
        self.assertEqual(missing,set())
        for name in shipped:self.assertTrue((here/name).is_file(),name)


if __name__=='__main__':unittest.main()
