"""Wake and window management for the signed-in Mac. No movement or model policy."""
import asyncio
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import uuid

import session_controls as controls

URL = 'http://127.0.0.1:8770/record-room'
SOURCE = Path(__file__).with_name('wake_agent.swift')
PROFILE = Path.home()/'Library/Application Support/Native Ziggy V3 Dashboard'
RUN = 'NATIVE_ZIGGY_RUN'


def helper():
    folder = Path.home()/'Library/Caches/ZiggyCompanion'
    target = folder/('wake-'+hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:20])
    if not target.exists():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            binary = Path(tmp)/'watch'
            subprocess.run(['/usr/bin/swiftc','-O',SOURCE,'-o',binary],check=True,
                           timeout=60,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            os.replace(binary, target)
    return target


def show_dashboard(profile=PROFILE, url=URL):
    """Use a dedicated, visible Chrome window. Never touch a personal profile."""
    profile.mkdir(parents=True, mode=0o700, exist_ok=True)
    try:
        pid = int(os.readlink(profile/'SingletonLock').rsplit('-',1)[-1])
        if pid > 1 and subprocess.run([helper(),'raise',str(pid)],timeout=5).returncode == 0:
            return 'raised'
    except (ValueError,OSError,subprocess.SubprocessError):
        pass
    subprocess.run(['/usr/bin/open','-na','Google Chrome','--args',
                    '--user-data-dir='+str(profile),'--no-first-run','--no-default-browser-check',
                    '--disable-background-mode','--disable-session-crashed-bubble','--app='+url],
                   check=True,timeout=8)
    return 'opened'


def get_local(path, timeout):
    # Do not follow redirects or use the user's proxy for the local control plane.
    link = http.client.HTTPConnection('127.0.0.1',8770,timeout=timeout)
    try:
        link.request('GET',path,headers={'X-Ziggy-Probe':'1'})
        response = link.getresponse()
        if response.status == 200:
            return response.read(4096)
    except (OSError,http.client.HTTPException):
        pass
    finally:
        link.close()
    return None


class Desktop:
    def __init__(self, login, mark):
        self.login, self.mark = login, mark
        self.stop = threading.Event()
        self.show = threading.Event()
        self.wake = threading.Event()
        self.watcher = None
        self.our_session = threading.Event()
        self.retries = 0
        if login:
            self.show.set()

    def event(self, event):
        if event == 'wake':
            self.mark('Mac awake')
            self.retries = 0
            self.wake.set()
        if self.login and event in ('wake','active'):
            self.show.set()

    def watch(self):
        while not self.stop.is_set():
            try:
                with subprocess.Popen([helper()],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                      text=True) as proc:
                    self.watcher = proc
                    if self.stop.is_set():
                        proc.terminate()
                        return
                    for line in proc.stdout:
                        self.event(line.strip())
            except (OSError,subprocess.SubprocessError):
                pass
            if not self.stop.is_set():
                self.mark('retrying wake observer')
                self.stop.wait(10)

    def windows(self):
        # Check the page only when requested. Closing Chrome never stops the robot.
        while not self.stop.is_set():
            if not self.show.wait(.5):
                continue
            if not self.our_session.is_set() or not get_local('/record-room', 1):
                self.stop.wait(1)
                continue
            self.show.clear()
            try:
                self.mark('dashboard '+show_dashboard())
                self.stop.wait(5)
            except (OSError,subprocess.SubprocessError):
                self.mark('dashboard launch unavailable')
                self.stop.wait(10)
                self.show.set()

    def start(self):
        threading.Thread(target=self.watch,daemon=True,name='mac-wake').start()
        if self.login:
            threading.Thread(target=self.windows,daemon=True,name='ziggy-window').start()

    def close(self):
        self.stop.set()
        if self.watcher is not None and self.watcher.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                self.watcher.terminate()


class WakeCheck:
    """Allow Reachy's existing reconnection and frame repair before a relaunch."""
    def __init__(self):
        self.started = None

    def begin(self):
        self.started = time.monotonic()
        self.wall = time.time()

    def inspect(self):
        if self.started is None:
            return None
        try:
            state = json.loads(get_local('/native/health', 2) or b'{}')
            if self.healthy(state):
                self.started = None
                return 'ready'
        except (TypeError,ValueError,AttributeError):
            pass
        if time.monotonic()-self.started >= 18:
            self.started = None
            return 'reconnect'
        return 'waiting'

    def healthy(self, status):
        now = time.monotonic()
        if not (status.get('conversation') and status.get('speaker') and status.get('observer')
                and status.get('scheduler',0) > self.started):
            return False
        if status.get('muted') is not True and not (
                status.get('mic',0) > self.started and 0 <= now-status['mic'] < 3):
            return False
        if status.get('paused') is True:
            return True
        return (status.get('frame',0) > self.started and 0 <= now-status['frame'] < 4 and
                status.get('review',0) > self.wall and 0 <= time.time()-status['review'] < 12)


async def ping(stream):
    """Run on the actual speech loop. A non-null session alone can be stale."""
    connection = stream.handler.connection
    if connection is None:
        return False
    pong = await connection._connection.ping()
    await asyncio.wait_for(pong, .65)
    return True


def health(stream, dashboard, media):
    # The status round trip runs through the same observer that schedules reminders.
    result = dashboard.request('status',{},timeout=.7)
    snapshot = result.get('data',{})
    active = False
    loop = stream._asyncio_loop
    if loop and loop.is_running():
        pending = asyncio.run_coroutine_threadsafe(ping(stream),loop)
        try:
            active = pending.result(.9)
        except Exception:
            pending.cancel()
    frame=dashboard.frame
    return dict(observer=bool(result.get('ok')), conversation=active,
                scheduler=snapshot.get('scheduler_tick',0),
                speaker=media.speaker_ready(),mic=media.last_mic,
                paused=dashboard.paused, muted=stream._mic_muted,
                frame=frame[0] if frame else 0, review=snapshot.get('last_review') or 0)


def save_state(name, **values):
    if os.environ.get(RUN):
        try:
            controls.save(name+'.json',dict(run=os.environ[RUN], **values))
        except OSError:
            # The observer must continue delivering alerts even on a full disk.
            print('SESSION_STATE_UNAVAILABLE',flush=True)


def state(name):
    try:
        data = json.loads((controls.LOCAL/(name+'.json')).read_text())
        if os.environ.get(RUN) and data.get('run') == os.environ[RUN]:
            return data
    except (OSError,ValueError,AttributeError):
        pass
    return {}


def remember_choices(stream, dashboard, stopping):
    previous = None
    while not stopping.is_set():
        flags = (bool(stream._mic_muted),bool(dashboard.paused),bool(dashboard.follow.wanted))
        if flags != previous:
            save_state('session-choices',muted=flags[0],paused=flags[1],follow=flags[2])
            previous = flags
        stopping.wait(.2)


def restore_choices():
    flags = state('session-choices')
    for name, key in (('muted','NATIVE_ZIGGY_START_MUTED'),('paused','NATIVE_ZIGGY_PAUSED'),
                      ('follow','NATIVE_ZIGGY_FOLLOW')):
        if type(flags.get(name)) is bool:
            os.environ[key] = str(int(flags[name]))


def restore_incident(safety):
    """Keep an unfinished check-in across a transport restart in this login only."""
    pending = state('session-check')
    identity = pending.get('identity')
    if not identity or pending.get('status') not in ('checking','alert'):
        return
    # An acknowledgment can win the race with a disconnect.
    for entry in reversed(safety.events):
        if entry.get('id') != identity:
            continue
        if entry['event'] in ('acknowledged','stood_down') or entry.get('outcome')=='okay':
            return
        if entry.get('outcome')=='help':
            pending['status']='alert'
            break
        if entry['event']=='incident':
            break
    now=safety.clock()
    safety.incident=dict(id=identity,state=pending['status'],reason='Check-in interrupted by reconnection',
        start=now,end=now,simulated=pending['simulated'],check_in_level=pending['level'],
        attempt=pending['attempt'],awaiting_response=True,deadline=None,delivery_deadline=now+30,
        announcement='Are you okay?',announcement_id=uuid.uuid4().hex, hazard='unknown', evidence='')
