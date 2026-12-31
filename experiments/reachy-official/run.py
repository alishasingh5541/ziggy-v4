"""Start one local Hugging Face server and one official Reachy Conversation App."""
import argparse
import session_controls as controls
import contextlib
import fcntl
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import status_voice
import wake_recovery as recovery

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1] if HERE.parent.name == 'experiments' else HERE.parent
VLM = ROOT / 'vlm'
LOCAL = HERE / '.runtime'
ROBOT = '10.77.0.2'
PORT = 8765
stop = threading.Event()
started = time.monotonic()
last_event = {}
guard = threading.Lock()


def mark(name):
    with guard:
        t = time.time()
        if t - last_event.get(name, 0) < 1:
            return
        last_event[name] = t
        temp = LOCAL / 'status.tmp'
        temp.write_text(json.dumps(dict(pid=os.getpid(), events=last_event)))
        temp.replace(LOCAL / 'status.json')
        print(f'{int(time.monotonic()-started):3}s  {name}', flush=True)


def options():
    env = {k: os.environ[k] for k in ('HOME','USER','LOGNAME','TMPDIR','LANG','LC_ALL','__CF_USER_TEXT_ENCODING') if k in os.environ}
    env.update(PATH='/usr/bin:/bin:/usr/sbin:/sbin', PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1',
               PYTHONUNBUFFERED='1', HF_HOME=str(LOCAL/'hf'), TORCH_HOME=str(LOCAL/'torch'),
               NLTK_DATA=str(LOCAL/'nltk_data'), DO_NOT_TRACK='1', HF_HUB_OFFLINE='1',
               HF_HUB_DISABLE_IMPLICIT_TOKEN='1', HF_HUB_DISABLE_TELEMETRY='1', TRANSFORMERS_OFFLINE='1',
               HF_REALTIME_CONNECTION_MODE='local', HF_REALTIME_WS_URL=f'ws://127.0.0.1:{PORT}/v1/realtime',
               REACHY_MINI_APP_TIMEOUT_MINUTES='0', REACHY_MINI_CUSTOM_PROFILE='default',
               REACHY_MINI_CAMERA_ENABLED='1', LOCAL_VAD_ENABLED='true', LOCAL_BARGE_IN_ENABLED='true',
               REALTIME_TRANSCRIPTION_LANGUAGE='auto', GESTURES_ENABLED='false',
               NO_PROXY=f'localhost,127.0.0.1,{ROBOT}')
    for key in ('NATIVE_ZIGGY_START_MUTED','NATIVE_ZIGGY_PAUSED','NATIVE_ZIGGY_FOLLOW',
                recovery.RUN,'ZIGGY_VISION','ZIGGY_CONVERSATION','ZIGGY_RECOGNIZER',status_voice.OFF_SINCE):
        if key in os.environ:env[key]=os.environ[key]
    if (HERE/'login.json').is_file():
        env['ZIGGY_DATA_DIR']=str(Path.home()/'Library/Application Support/Ziggy/vlm/data')
    return env


def commands():
    chosen=controls.validate(controls.current())
    conversation=controls.paths()[chosen['conversation']]
    native = VLM/'models/native'
    parakeet, qwen = native/'parakeet', native/'qwen_voice'
    for path in (conversation, parakeet, qwen):
        if not (path/'config.json').is_file() or not list(path.glob('*.safetensors')):
            raise RuntimeError('Missing offline weights for ' + path.name)
    for path in ('torch/hub/snakers4_silero-vad_master/src/silero_vad/data/silero_vad.jit',
                 'nltk_data/tokenizers/punkt_tab/english', 'nltk_data/taggers/averaged_perceptron_tagger_eng'):
        if not (LOCAL/path).exists():
            raise RuntimeError('Missing offline resource ' + path)
    recognition=['--stt','parakeet-tdt','--parakeet_tdt_model_name',parakeet]
    if chosen.get('recognizer','parakeet')!='parakeet':
        recognition=['--stt','mlx-audio-whisper','--mlx_audio_whisper_model_name',controls.whisper_path()]
    server = [HERE/'.venv/bin/python','-Bs',HERE/'gemma_stream.py',
              'serve','--host','127.0.0.1','--port',str(PORT),'--vad','silero','--no_smart_turn',
              *recognition,
              '--llm_backend','mlx-lm','--model_name',conversation,'--llm_is_vlm','--llm_gen_max_new_tokens','384','--stream_batch_sentences','1',
              '--tts','qwen3','--qwen3_tts_model_name',qwen,'--detect_llm_output_language','true','--log_transcripts','false']
    client = [HERE/'client-env/bin/python','-Bs',HERE/'client.py',native/'silero']
    return server, client


def occupied(port):
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=.35):
            return True
    except OSError:
        return False


class DeviceInUse(RuntimeError):
    """Another Reachy app or a disconnected cable temporarily took the device."""


class Reconnect(RuntimeError):
    """Discard a stalled stream without changing the user's selected models."""


class SessionRunning(RuntimeError):
    """Another session holds the ports, for example one started by hand. Not a fault."""


def robot_available():
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def get(route):
        with local.open(f'http://{ROBOT}:8000/api/{route}', timeout=2) as r:
            return json.load(r)
    try:
        status = get('daemon/status')
        return (status.get('state') == 'running' and not status.get('no_media', True)
                and not status.get('simulation_enabled') and get('apps/current-app-status') is None
                and get('daemon/robot-app-lock-status').get('state')=='free')
    except (OSError,ValueError,AttributeError):
        return False


# Keep operational timestamps only. Upstream programs can print speech even
# with transcript logging disabled. Never forward raw stdout to a log file.
SIGNALS = {
    'VIDEO_REFRESH_REQUESTED':'camera full frame requested',
    'VIDEO_REFRESH_UNAVAILABLE':'camera refresh unavailable',
    'VIDEO_INTERRUPTED':'camera interrupted',
    'VIDEO_RECONNECTING':'reconnecting video',
    'VIDEO_RETRY_FAILED':'camera retry failed',
    'VIDEO_REPAIR_FEED':'receiving replacement video',
    'VIDEO_PRIMARY_FEED':'primary video returned',
    'VIDEO_CONVERSION_FAILED':'camera conversion failed',
    'VIDEO_SAMPLE_EXPIRED':'stale picture discarded',
    'VIDEO_REVIEW_RESUMED':'fresh camera review completed',
    'SESSION_STATE_UNAVAILABLE':'local recovery settings unavailable',
    'VIDEO_WARNING_SPOKEN':'camera interruption announced',
    'VIDEO_WARNING_FAILED':'camera announcement unavailable',
    'REACHY_ONBOARD_TRACKING':'onboard tracking acknowledged',
    'REACHY_PITCH_CORRECTION':'single downward correction requested',
    'REACHY_POSE_WAIT':'waiting for fresh head position',
    'REACHY_ONBOARD_HOLD':'onboard page hold acknowledged',
    'REACHY_MOTION_STOPPED':'onboard motion unavailable',
    'SDK_GAZE_FALLBACK':'camera calibration unavailable, using basic framing',
    'SDK_SWAY_UNAVAILABLE':'speech movement unavailable',
    'No progress on tilt':'tilt stopped for missing progress',
    'No progress on yaw':'turn stopped for missing progress',
    'No progress on roll':'roll stopped for missing progress',
    'PAGE_CAMERA_FALLBACK':'document preview fallback', 'PAGE_BURST_SELECTED':'document frame selected',
    'PAGE_PLAYBACK_COMPLETE':'page playback finished',
    'PAGE_PLAYBACK_INTERRUPTED':'page playback stopped','PAGE_PLAYBACK_MISSING':'no page playback',
    'ROOM_SCAN_STOPPED_STALL':'scan stopped for stalled motion',
    'ROOM_SCAN_STOPPED_TRACKING_ERROR':'scan stopped for position lag',
    'ROOM_SCAN_STOPPED_SETTLE_POSITION':'scan stopped for final position',
    'ROOM_SCAN_STOPPED_START_POSITION':'scan stopped for initial position',
    'ROOM_SCAN_STOPPED_FEEDBACK':'scan stopped for invalid motor feedback',
    'ROOM_SCAN_SETTLE_TIMEOUT':'scan view skipped while settling',
    'ROOM_SCAN_TRAVEL_TIMEOUT':'scan travel timed out',
    'ROOM_SCAN_STOPPED':'object search motion stopped',
    'ROOM_SCAN_BUSY':'Reachy is busy, search stopped',
    'ROOM_SCAN_FRAME front':'search captured center',
    'ROOM_SCAN_FRAME left':'search captured left',
    'ROOM_SCAN_FRAME right':'search captured right',
    'VOICE_STANDBY_RESTORED':'assistant replied',
    'LOCAL_STANDBY_FILTERED':'standby ignored a turn',
    'LOCAL_WAKE_RECOVERED':'standby verified a short wake request',
    'LOCAL_WAKE_RETRY_FAILED':'wake verification unavailable',
    'VOICE_STANDBY_ACCEPTED':'voice standby accepted, video paused',
    'VOICE_WAKE_ACCEPTED':'voice wake accepted',
    'REACHY_REST_CONFIRMED':'Reachy resting',
    'REACHY_AWAKE_CONFIRMED':'Reachy awake',
    'VOICE_VIDEO_RESTORE_FAILED':'video still paused after wake',
    'ROOM_SCAN_NO_FRAME':'search view unavailable',
    'ROOM_SCAN_REVIEWED':'local room search reviewed',
    'ROOM_SCAN_MODEL_ERROR':'room search model error',
    'Uvicorn running on http://127.0.0.1:8765': 'models ready',
    'REACHY_TALK_READY':'Talk page on http://127.0.0.1:8770/',
    'PUBLIC_QUERY_STARTED':'public lookup started', 'PUBLIC_QUERY_VERIFIED':'public lookup verified',
    'PUBLIC_QUERY_UNAVAILABLE':'public lookup unavailable',
    'PAGE_MODEL_READ':'page read locally','PAGE_MODEL_ERROR':'page model error',
    'PAGE_PHOTO_READY':'photo captured','PAGE_REQUEST':'looking for page',
    'PAGE_NO_PHOTO':'no readable photo',
    'LOCAL_PAGE_FOLLOWUP':'answer from saved page',
    'PAGE_MODEL_LIMIT':'summary hit token limit',
    'PAGE_MODEL_TIMEOUT':'summary deadline reached',
    'PAGE_MODEL_UNREADABLE':'no clear document summary',
    'PAGE_WAITING_FOR_VIEW':'waiting for a clearer page',
    'PAGE_MODEL_STARTED':'reading the camera still locally',
    'LOCAL_INTENT_UNAVAILABLE':'intent selection unavailable',
    'LOCAL_INTENT ':'local intent selected',
    'OBSERVER_READY':'background model ready', 'REVIEW_READY':'video reviewed',
    'SPEAKER_FOLLOW_STOPPED_POSE_FEEDBACK':'speaker following stopped due to head position',
    'SPEAKER_FOLLOW_STOPPED_LEVEL_REFERENCE':'speaker following stopped during upright check',
    'REVIEW_ERROR':'review error', 'OBSERVER_OFFLINE':'observer stopped',
    'NOTICE_DELIVERED':'spoken notice', 'NOTICE_FAILED':'spoken notice unavailable',
    'REMINDER_CHECK_FAILED':'reminder schedule unreadable',
    'COVERAGE_OFF':'awake with the camera off, no fall checks',
    'COVERAGE_BLOCKED':'camera view unusable, fall checks cannot see the room',
    'COVERAGE_RESTORED':'fall checks can see the room',
    'COVERAGE_NOTICE_SPOKEN':'coverage notice spoken', 'COVERAGE_NOTICE_FAILED':'coverage notice unavailable',
    'STATUS_BACK_SPOKEN':'said how long Ziggy was off', 'STATUS_BACK_FAILED':'could not say how long Ziggy was off',
    'STATUS_BACK_QUIET':'sleeping hours, time off not said',
    'LOCAL_PROFILE_RECOVERED':'saved profile restored from the previous copy',
    'LOCAL_PROFILE_RESET':'saved profile unreadable and set aside', 'LOCAL_PROFILE_READY': 'local profile verified', 'MEDIA_READY':'wired microphone and camera ready',
    'Using direct Hugging Face realtime endpoint ws://127.0.0.1:8765':'local connection',
    'Realtime session updated successfully': 'connected', 'Queued startup greeting prompt': 'greeting requested',
    'MAC_VOICE_READY': 'speech synthesized', 'Qwen3-TTS generated': 'speech synthesized', 'role=user content=':'heard a turn',
    'role=assistant content=':'assistant replied','speech to first':'turn audio',
    'Audio send chain ready':'speaker connected', 'Wired audio output':'speaker audio',
    'Realtime websocket closed unexpectedly':'connection lost',
    'Realtime session.update failed':'connection failed', 'Camera is disabled':'camera disabled',
    'No frame available from camera':'no image', 'camera question=':'camera requested',
    'VAD unavailable':'VAD unavailable','Local VAD unavailable':'VAD unavailable',
    'Traceback (most recent call last)': 'process error',
}


def events(stream, title):
    with stream:
        for line in stream:
            if line.startswith(('ASSISTANT:', 'USER:')):
                continue
            for pattern, label in SIGNALS.items():
                if pattern in line:
                    if title == 'server' and label == 'speech synthesized' and 'connected' not in last_event:
                        break
                    mark(label)
                    break


@contextlib.contextmanager
def process(cmd, title, reader=None):
    env=options()
    if reader is not None:
        env['ZIGGY_READER_FD']=str(reader.fileno())
    p = subprocess.Popen(cmd, cwd=LOCAL, env=env, stdin=subprocess.DEVNULL,
                         pass_fds=() if reader is None else (reader.fileno(),),
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace',
                         start_new_session=True)
    thread = threading.Thread(target=events,args=(p.stdout,title),daemon=True)
    thread.start()
    try:
        yield p
    finally:
        if p.poll() is None:
            try:
                os.killpg(p.pid,signal.SIGINT if title == 'server' else signal.SIGTERM)
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid,signal.SIGKILL)
                p.wait()
            except ProcessLookupError:
                pass
        thread.join(1)


# Set once a session has spoken its greeting. A failure before that means the
# selection could not start. A failure after it is a fault to retry as it was.
greeted = threading.Event()
# Marks a recognizer that is standing in for the one the person chose.
STAND_IN = 'ZIGGY_RECOGNIZER_STAND_IN'
# Says on this Mac's speaker when a session is down. Off until main() turns it on.
status = status_voice.StatusVoice()


def data_folder():
    """Where the sessions keep the saved profile."""
    return options().get('ZIGGY_DATA_DIR') or VLM/'data'


def pass_time_off():
    """After an unplanned stop, let the next session say how long Ziggy was off."""
    began=status.off_since()
    if began is None:
        os.environ.pop(status_voice.OFF_SINCE,None)
    else:
        os.environ[status_voice.OFF_SINCE]=str(int(began))


def remember_working_selection():
    """Save what just greeted as the person's choice, unless it is a stand-in."""
    if STAND_IN not in os.environ:
        controls.save('model-choice.json',controls.current())


def run(test=None, desktop=None):
    greeted.clear()
    if any(occupied(port) for port in (8765,8767,8768,8769,8770)):
        raise SessionRunning('Another session is running. Leave it undisturbed.')
    server, client = commands()
    mark('loading local speech and vision')
    requests, device=socket.socketpair()
    with requests, device, process(server,'server',None if test else requests) as backend:
        requests.close()
        until = time.monotonic()+165
        while 'models ready' not in last_event:
            if stop.wait(.3): return
            if backend.poll() is not None or time.monotonic()>until:
                raise RuntimeError('Speech server could not load')
        if test:
            subprocess.run([client[0],'-Bs',HERE/'check.py',client[-1],*test],
                           cwd=LOCAL,env=options(),check=True,timeout=130)
            return
        if not robot_available():
            mark('waiting for Reachy on Ethernet')
            # Said on the Mac only if the wait goes on. A robot that is slow to
            # start is not a fault.
            status.waiting('robot')
            while not robot_available():
                if stop.wait(4): return
                if backend.poll() is not None: raise RuntimeError('Backend stopped')
        status.reached()
        pass_time_off()
        mark('starting official Reachy Conversation App')
        with process(client,'client',device) as app:
            device.close()
            deadline = time.monotonic()+170
            offline = 0
            ready=False
            wake = recovery.WakeCheck()
            while not stop.wait(2):
                if desktop and 'Talk page on http://127.0.0.1:8770/' in last_event:
                    desktop.our_session.set()
                if not ready and 'connected' in last_event and 'assistant replied' in last_event:
                    remember_working_selection()
                    greeted.set()
                    ready=True
                    off=status.resumed()
                    if off is not None:
                        mark('working again after an unplanned stop')
                if app.poll() is not None:
                    action=controls.collect(app.pid)
                    if action:
                        return action
                if app.poll() is not None or backend.poll() is not None:
                    if not robot_available():
                        raise DeviceInUse('Waiting for the other Reachy session to end')
                    if wake.started is not None or (desktop and desktop.wake.is_set()):
                        raise Reconnect('Connection lost on wake')
                    raise RuntimeError('An app exited')
                if 'connected' not in last_event and time.monotonic()>deadline:
                    raise RuntimeError('Connection timed out')
                if 'connected' in last_event and 'assistant replied' not in last_event and time.time()-last_event['connected']>55:
                    raise RuntimeError('No response to greeting')
                offline = 0 if robot_available() else offline+1
                if offline >= 3:
                    raise DeviceInUse('Lost access to Reachy')
                if desktop and ready and desktop.wake.is_set():
                    desktop.wake.clear()
                    wake.begin()
                    mark('checking media after Mac wake')
                if not offline and ready:
                    result=wake.inspect()
                    if result=='ready':
                        desktop.retries=0
                        mark('fresh media and speech after wake')
                    elif result=='reconnect':
                        raise Reconnect('Media did not resume')


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('--test', nargs='+')
    parser.add_argument('--login',action='store_true')
    parser.add_argument('--paused',action='store_true',help='Start with microphone muted and video monitoring paused')
    args=parser.parse_args()
    if args.paused:
        os.environ.update(NATIVE_ZIGGY_START_MUTED='1',NATIVE_ZIGGY_PAUSED='1')
    selected=controls.saved() if not args.test else controls.current()
    wanted=selected.get('recognizer')
    tried=set()
    LOCAL.mkdir(mode=0o700,exist_ok=True)
    for sig in (signal.SIGINT,signal.SIGTERM): signal.signal(sig,lambda *_:stop.set())
    global status
    with (LOCAL/'run.lock').open('a+') as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise SystemExit('A local conversation is already running')
        desktop=None
        watching=threading.Event()
        status=status_voice.StatusVoice(
            enabled=not args.test and status_voice.wanted(args.login), folder=data_folder,
            speak=status_voice.speak, listening=lambda:'connected' in last_event, log=mark)
        if not args.test:
            # Read before the first mark() replaces the file. A launcher that was
            # killed, or lost power, never wrote 'stopped'.
            status.carry(status_voice.unclean_stop(LOCAL/'status.json'))
            if status.off_since() is not None:
                mark('the previous launcher ended without stopping cleanly')
            os.environ[recovery.RUN]=uuid.uuid4().hex
            desktop=recovery.Desktop(args.login,mark)
            desktop.start()
            if status.enabled:
                threading.Thread(target=status.watch,args=(watching,),daemon=True,name='status-voice').start()
        try:
            while not stop.is_set():
                if desktop:
                    desktop.our_session.clear()
                last_event.clear()
                handoff=False
                try:
                    if STAND_IN in os.environ and greeted.is_set():
                        # The stand-in got one session going. Try the chosen recognizer again.
                        os.environ.pop(STAND_IN)
                        tried.discard('recognizer')
                        if wanted:
                            selected['recognizer']=wanted
                    os.environ.update(ZIGGY_VISION=selected['vision'],ZIGGY_CONVERSATION=selected['conversation'],
                                      ZIGGY_RECOGNIZER=selected.get('recognizer','parakeet'))
                    action=run(args.test,desktop)
                    # A session that ended on request is not a fault to announce.
                    status.resumed()
                    if not action:
                        return
                    os.environ.update(NATIVE_ZIGGY_START_MUTED=str(int(action['muted'])),
                                      NATIVE_ZIGGY_PAUSED=str(int(action['paused'])))
                    if action['kind']=='handoff':
                        handoff=True
                        status.handed_over()
                        raise DeviceInUse('Waiting for the phone session to end')
                    if action['kind']=='sleep':
                        import voice_commands
                        # Full sleep supersedes voice standby. Waking from the
                        # separate, microphone-off page restores normal conversation.
                        voice_commands.set_state(False)
                        mark('sleeping')
                        controls.standby(stop,action['rested'])
                        # Only the dashboard's explicit Wake button can leave standby.
                        desktop.wake.clear()
                    else:
                        selected=controls.validate(action['models'])
                        wanted=selected.get('recognizer')
                        tried=set()
                        os.environ.pop(STAND_IN,None)
                except Reconnect:
                    recovery.restore_choices()
                    mark('restarting one local session after wake')
                    if greeted.is_set(): status.resumed()
                    status.stopped('fault')
                    desktop.retries+=1
                    desktop.wake.set()  # Also verify the replacement after its greeting.
                    desktop.show.set()
                    stop.wait(min(60, 2**min(6,desktop.retries-1)))
                except DeviceInUse:
                    recovery.restore_choices()
                    mark('waiting for Reachy handoff')
                    if not handoff:
                        # Nobody asked for this. The robot is off, unplugged or taken by another app.
                        if greeted.is_set(): status.resumed()
                        status.stopped('robot')
                    while not stop.wait(4):
                        if robot_available():
                            break
                except (RuntimeError,ValueError) as fault:
                    recovery.restore_choices()
                    # Another running session may be working well. Saying that
                    # Ziggy has stopped would be a false alarm.
                    if not args.test and not isinstance(fault,SessionRunning):
                        if greeted.is_set(): status.resumed()
                        status.stopped('fault')
                    # A crash after a healthy start says nothing about the
                    # selection. Changing it then would, for example, replace
                    # the recognizer that understands Hindi after any fault.
                    step=None if args.test or greeted.is_set() else controls.fallback(selected,tried)
                    if step:
                        name,selected=step
                        tried.add(name)
                        if name=='recognizer':
                            os.environ[STAND_IN]='1'
                            mark('speech recognizer unavailable, using Parakeet for now')
                        else:
                            mark('model unavailable, restoring Gemma')
                        continue
                    if not args.login: raise
                    mark('waiting to retry')
                    stop.wait(30)
        finally:
            watching.set()
            status.wake.set()
            if desktop:
                desktop.close()
            mark('stopped')


if __name__=='__main__':
    main()
