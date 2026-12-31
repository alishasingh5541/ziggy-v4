"""Connect Native Ziggy's existing safety and reminder backend to Pollen's LocalStream."""
import asyncio
import base64
import contextlib
import json
import logging
import os
from pathlib import Path
import queue
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import wave

from run import HERE, ROBOT, VLM, options
from camera_health import CameraHealth, GAP, spoken_warning
from monitoring_gaps import Coverage, message as coverage_message, quiet_hours
from spoken_messages import say
import status_voice


def report(name):
    print(name, flush=True)


@contextlib.contextmanager
def observer(data):
    parent, child = socket.socketpair()
    env = options()
    env.update(ZIGGY_DATA_DIR=str(data), NATIVE_ZIGGY='1')
    with parent, child:
        task = subprocess.Popen([VLM/'.venv/bin/python','-Bs',HERE/'observe.py',str(child.fileno()),VLM],
                                pass_fds=(child.fileno(),), env=env, cwd=VLM, stdin=subprocess.DEVNULL)
        child.close()
        try:
            parent.settimeout(120)
            with parent.makefile('rb') as events:
                if json.loads(events.readline())['kind']!='ready':
                    raise RuntimeError('Visual model not ready')
                parent.settimeout(None)
                report('OBSERVER_READY')
                try:
                    yield parent, events
                finally:
                    # Release the other thread's blocked readline before close()
                    # waits on its buffer lock, including failed test sessions.
                    try: parent.shutdown(socket.SHUT_RDWR)
                    except OSError: pass
        finally:
            try: task.wait(3)
            except subprocess.TimeoutExpired:
                task.terminate()
                try: task.wait(4)
                except subprocess.TimeoutExpired:
                    task.kill()
                    task.wait()


def notice_samples(text,locale):
    # The conversation model must never rewrite an alert or a medication label.
    from local_voice import voice as local_voice
    from home_actions import spoken_text
    text = spoken_text(text)
    if not text:
        raise ValueError('Empty speech')
    pcm=local_voice.render(text,locale)
    if pcm:
        return pcm
    voice = {'es':'Mónica (Spanish (Spain))','hi':'Lekha'}.get(locale[:2], 'Samantha')
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/'notice.wav'
        from speaking import pace
        # Only name a rate if the person asked for one. 175 words a minute is the usual rate.
        rate=[] if pace()==1 else ['-r',str(round(175*pace()))]
        subprocess.run(['/usr/bin/say','-v',voice,*rate,'-o',path,'--data-format=LEI16@16000','-f','-'],
                       input=text, text=True, timeout=7, check=True)
        with wave.open(str(path),'rb') as stream:
            if (stream.getframerate(),stream.getsampwidth(),stream.getnchannels())!=(16000,2,1):
                raise RuntimeError('Unexpected voice format')
            return stream.readframes(stream.getnframes())


def write(link, **record):
    link.sendall((json.dumps(record)+'\n').encode())


async def wait_for_audio(handler, timeout):
    """Wait only for playback. The realtime handler's finish_speaking is for shutdown."""
    deadline = time.monotonic() + timeout
    while handler.playback_pending_frames or time.monotonic() < handler.playback_until:
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(.04)
    return True


def spoken_locale(folder=None):
    """The language saved for spoken reminders. Local safety notices use it too."""
    try:
        path=Path(folder or os.environ.get('ZIGGY_DATA_DIR',VLM/'data'))/'care-profile.json'
        locale=json.loads(path.read_text())['profile'].get('reminder_locale')
        return locale if locale in ('en_US','es_ES','hi_IN') else 'en_US'
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return 'en_US'


class ReminderQueue:
    """Reminders waiting for a quiet moment.

    The observer offers a reminder again every minute until it hears that the
    words were played. One that is still waiting here, or was just played,
    must not be queued a second time.
    """
    def __init__(self):
        self.items=queue.SimpleQueue()
        self.waiting=set()
        self.said=[]

    def offer(self,event):
        identity=event.get('id')
        if identity in self.waiting or identity in self.said:
            return False
        self.waiting.add(identity)
        self.items.put(event)
        return True

    def empty(self):
        return self.items.empty()

    def get(self):
        return self.items.get()

    def again(self,item):
        self.items.put(item)

    def done(self,item,spoken):
        self.waiting.discard(item.get('id'))
        if spoken:
            self.said=(self.said+[item.get('id')])[-64:]


CUE_AFTER = .3    # a request that is known to be slow is acknowledged this soon
CUE_AGAIN = 12    # and again this often while the answer is still being worked out
CUE_LIMIT = 60    # nothing Ziggy does takes longer than this


class WaitingCue:
    """Say "Looking now" when an answer will take a while, instead of nothing.

    `speak(name, locale, over)` plays one sentence and returns whether it did.
    The cue ends as soon as reply audio arrives, someone speaks, or the
    request is dropped. A new request takes over from the previous one.
    """
    def __init__(self, speak, clock=time.monotonic):
        self.speak = speak
        self.clock = clock
        self.lock = threading.Lock()
        self.current = None

    def finish(self):
        with self.lock:
            current, self.current = self.current, None
        if current is not None:
            current.set()

    def start(self, name, locale, cancelled=lambda: False, after=CUE_AFTER):
        self.finish()
        done = threading.Event()
        with self.lock:
            self.current = done
        thread = threading.Thread(target=self.run, args=(done, name, locale, cancelled, after),
                                  daemon=True, name='Waiting-cue')
        thread.start()
        return thread

    def run(self, done, name, locale, cancelled, after):
        started = self.clock()
        due = started+after
        def over():
            return done.is_set() or cancelled()
        while not done.wait(.05):
            now = self.clock()
            if over() or now-started > CUE_LIMIT:
                return
            if now < due:
                continue
            try:
                spoken = self.speak(name, locale, over)
            except Exception:
                # A courtesy. It must never cost the person the answer itself.
                report('WAITING_CUE_FAILED')
                return
            if spoken:
                name = 'wait.still'
            # Another cue may be playing, such as "bring the page closer".
            due = self.clock()+(CUE_AGAIN if spoken else 1)


def reminder_blocked(incident, waiting):
    """A reminder yields to a safety question, not to an alert already spoken.

    An open alert can last a long time. Holding every reminder until someone
    answers it would trade one risk for another.
    """
    return bool(incident and waiting)


async def announce(handler, event, audio, current_incident):
    """Send a local notice through Reachy's player and leave its microphone live."""
    import numpy as np
    if event.get('reader_cue'):
        # A cue is part of the current turn. Never interrupt it or a safety prompt.
        if (current_incident() or handler.playback_epoch!=event['epoch']
                or handler.playback_pending_frames or handler.playback_until>time.monotonic()):
            return False
    elif event.get('reminder', False):
        if current_incident():
            return False
        # A busy conversation must not block a safety prompt behind a
        # reminder. The scheduler retains a deferred reminder separately.
        if (not handler._response_done_event.is_set() or handler.playback_pending_frames
                or handler.playback_until>time.monotonic() or current_incident()):
            return False
    else:
        if current_incident() != event['incident']:
            return False
        await handler.interrupt()
        if current_incident() != event['incident']:
            return False
    samples = np.frombuffer(audio, dtype='<i2').reshape(1, -1)
    epoch = handler.playback_epoch
    handler.playback_frame_epochs[id(samples)] = epoch
    handler.playback_pending_frames += 1
    await handler.output_queue.put((16000, samples))
    if event.get('reminder'):
        until=time.monotonic()+samples.size/16000+4
        while handler.playback_pending_frames or time.monotonic()<handler.playback_until:
            if current_incident() or time.monotonic()>until:
                return False
            await asyncio.sleep(.04)
        return epoch == handler.playback_epoch
    drained = await wait_for_audio(handler, samples.size / 16000 + 4)
    return drained and epoch == handler.playback_epoch


def monitor(robot, stream, link, events, stopping, dashboard, manager):
    health = CameraHealth(paused=dashboard.paused)
    dashboard.camera_health = health
    speech=dashboard.outbox
    pending=queue.SimpleQueue()
    reminders=ReminderQueue()
    from voice_commands import direct_help
    incident=None
    # True while a safety question is being asked or its reply window is open.
    # An open alert that is not mid-question must not hold back a reminder.
    safety_waiting=False
    # Whether the latest review could see the room. None when not known.
    view_uncertain=None
    # The camera IPC channel also carries check-in state. Serialize all writes
    # off the observer thread so large page images never stall safety delivery.
    replies=queue.SimpleQueue()
    user_start=None
    voice_turn=None
    reminder_until=0
    started=time.monotonic()
    last_review=started
    problems=0
    follow=dashboard.follow
    onboard=getattr(type(robot), "onboard", False)
    if onboard:
        follow.after_wake=dashboard.awake
        follow.on_rest_failed=dashboard.motion_failed
        dashboard.rest_control=follow.request_rest
        if dashboard.quiet or dashboard.restore_camera:
            follow.request_rest(dashboard.quiet)
    cue_sent=False
    dashboard.page_audio=threading.Event()
    if getattr(type(robot.media),'document_burst',None):
        dashboard.document_burst=robot.media.document_burst

    def can_follow():
        return not (stream._mic_muted or dashboard.quiet or dashboard.paused or dashboard.reading
                    or dashboard.searching or (incident and not onboard) or dashboard.changing.locked()
                    or stopping.is_set())

    def speaker_direction():
        from follow import bearing
        if can_follow() and not handler.playback_pending_frames and handler.playback_until <= time.monotonic():
            return bearing(ROBOT)

    def speak_wait(name,locale,over):
        """Runs on the cue's own thread. Same priority as the page cue: it never interrupts."""
        if not stream._asyncio_loop or not handler.connection:
            return False
        epoch=handler.playback_epoch
        samples=notice_samples(say(name,locale),{'es':'es_ES','hi':'hi_IN'}.get((locale or 'en')[:2],'en_US'))
        async def play():
            # The reply may have started while this was being voiced.
            if over():
                return False
            return await announce(handler,dict(reader_cue=True,epoch=epoch),samples,lambda:incident)
        return asyncio.run_coroutine_threadsafe(play(),stream._asyncio_loop).result(15)

    waiting_cue=WaitingCue(speak_wait)

    def waiting(name,locale,cancelled=lambda:False,after=CUE_AFTER):
        waiting_cue.start(name,locale,lambda:bool(cancelled() or stopping.is_set() or incident or dashboard.quiet),after)
    dashboard.waiting=waiting

    def volume(change):
        from onboard import MotionError, RobotAPI
        from speaking import change_volume
        try:
            result=change_volume(RobotAPI(ROBOT),change)
        except (MotionError,KeyError,TypeError,ValueError):
            report('VOLUME_UNAVAILABLE')
            return None
        report('VOLUME_'+str(result['volume']))
        return result
    dashboard.volume=volume

    def activity(event):
        nonlocal user_start,voice_turn,cue_sent
        stream._dispatch_activity(event)
        dashboard.delivery.activity(event,handler)
        if event=='user_speech_started':
            robot.quiet_motion()
        if event=='response_created':
            cue_sent=False
        if event in ('assistant_audio_delta','user_speech_started'):
            waiting_cue.finish()
        if event=='assistant_audio_delta':
            if dashboard.reading:
                # Page cues are injected locally. Only actual response audio
                # may start the readback clock.
                dashboard.page_audio.set()
            elif not cue_sent and not dashboard.searching and not incident and not dashboard.quiet:
                cue_sent=True
                robot.acknowledge_speech()
        if (not onboard and follow is not None and event in ('user_speech_started','user_speech_stopped')
                and can_follow() and not handler.playback_pending_frames
                and handler.playback_until <= time.monotonic()):
            follow.speech()
        if event=='user_speech_started':
            user_start=time.time()
            voice_turn=incident

    def transcript(role,text,final):
        nonlocal user_start,voice_turn
        stream._dispatch_transcript(role,text,final)
        if role=='user' and final:
            if ((user_start and voice_turn and voice_turn==incident) or time.time()<reminder_until
                    or (not voice_turn and direct_help(text))):
                speech.put(dict(kind='spoken',text=text,start=user_start or time.time(),
                                end=time.time(),incident=voice_turn))
            user_start=voice_turn=None

    handler=stream.handler
    handler.set_activity_observer(activity)
    handler.set_transcript_observer(transcript)

    def abort():
        if not stopping.is_set():
            report('OBSERVER_OFFLINE')
            stopping.set()

    # Camera reads can time out for a second. Deliver spoken replies,
    # check-in acknowledgments and dashboard commands independently.
    send_lock=threading.Lock()

    def forward_controls():
        try:
            while not stopping.is_set():
                try:
                    message=speech.get(timeout=.15)
                except queue.Empty:
                    continue
                with send_lock:
                    write(link,**message)
        finally: abort()

    def capture():
        next_review=0.
        last_input=None
        warmup=0
        was_backup=False
        feed=None
        wired=hasattr(type(robot.media),'monitor_feed')
        generation=health.generation
        try:
            while not stopping.is_set():
                if generation!=health.generation or dashboard.paused:
                    if feed is not None:
                        feed.close()
                        feed=None
                    generation=health.generation
                    next_review=0.
                    last_input=None
                    warmup=0
                    was_backup=False
                if dashboard.paused:
                    stopping.wait(.08)
                    continue
                started_at=time.monotonic()
                if wired:
                    if feed is None:
                        feed=robot.media.monitor_feed(report)
                    result=feed.read()
                    if result is None:
                        stopping.wait(.04)
                        continue
                    acquired,jpeg=result
                else:
                    # Compatibility path for the in-memory replay harness.
                    acquired=started_at
                    jpeg=robot.media.get_frame_jpeg()
                if not jpeg or len(jpeg)>=590000 or dashboard.paused:
                    report('No frame available from camera')
                    stopping.wait(.05)
                    continue
                backup=bool(feed and feed.using_backup)
                if stopping.is_set() or not health.frame(acquired,generation,backup):
                    continue
                stamp=time.time()-(time.monotonic()-acquired)
                dashboard.frame=(acquired,jpeg)
                # Rebuild the first four-picture window from fresh samples.
                # Keep the normal ongoing Gemma cadence unchanged.
                restart=(backup and not was_backup) or (last_input is not None and acquired-last_input>=GAP)
                if restart:
                    warmup=4
                if restart or started_at>=next_review:
                    last_input=acquired
                    was_backup=backup
                    warmup=max(0,warmup-1)
                    next_review=started_at+(.23 if warmup else .48)
                    sample=dict(captured_at=stamp,frame='data:image/jpeg;base64,'+base64.b64encode(jpeg).decode())
                    with send_lock:
                        write(link,kind='frame',sample=sample,discontinuity=restart)
                interval=.125 if (dashboard.reading and dashboard.reader_stage!='captured') or dashboard.searching else (
                    .25 if warmup or (not onboard and follow is not None and follow.needs_preview()) else .5)
                stopping.wait(max(.01,interval-(time.monotonic()-started_at)))
        finally:
            abort()
            if feed is not None:
                feed.close()

    def receive():
        nonlocal incident,safety_waiting,last_review,problems,view_uncertain
        try:
            for line in events:
                event=json.loads(line)
                if event['kind']=='control':
                    dashboard.receive(event)
                    if event.get('monitor') is not None:
                        health.reset(not event['monitor'])
                        last_review=time.monotonic()
                        problems=0
                        view_uncertain=None
                elif event['kind']=='reviewed':
                    if last_review==started: report('REVIEW_READY')
                    last_review=time.monotonic()
                    if event.get('frame_times'):
                        health.reviewed(last_review-(time.time()-event['frame_times'][0])+.005)
                    problems=0
                    view_uncertain=event.get('uncertain')
                elif event['kind']=='review_error':
                    problems+=1
                    view_uncertain=None
                    report('REVIEW_ERROR')
                elif event['kind']=='incident':
                    incident=event['id']
                    # An observer that does not say is treated as mid-question.
                    safety_waiting=bool(incident and event.get('waiting',True))
                    if incident:
                        waiting_cue.finish()
                        dashboard.delivery.cancel()
                        dashboard.clear_photo()
                    if onboard and follow is not None:
                        follow.set_incident(bool(incident))
                    elif incident and follow is not None:
                        follow.reset()
                        robot.quiet_motion()
                    if 'ZIGGY_READER_FD' in os.environ:
                        replies.put({'turn_priority':incident if event.get('state')=='checking' else None})
                elif event['kind']=='prompt':
                    if event.get('reminder'):
                        reminders.offer(event)
                    else:
                        pending.put(event)
        finally: abort()

    def notices():
        nonlocal reminder_until
        review_grace=0.
        try:
            while not stopping.is_set():
                if health.snapshot()['state']=='interrupted':
                    # Keep the voice session and any pending check-in alive while
                    # the independent receiver repairs a missing camera stream.
                    review_grace=time.monotonic()
                if not dashboard.paused and not incident and (
                        time.monotonic()-max(last_review,review_grace)>32 or problems>=4):
                    abort()
                    return
                if not stream._asyncio_loop or not handler.connection:
                    stopping.wait(.2)
                    continue
                try:
                    item=pending.get(timeout=.12)
                except queue.Empty:
                    if (reminder_blocked(incident,safety_waiting) or reminders.empty() or handler.playback_pending_frames or
                            handler.playback_until>time.monotonic() or not handler._response_done_event.is_set()):
                        continue
                    item=reminders.get()
                reminder=item.get('reminder',False)
                delivered=False
                try:
                    samples=notice_samples(item['text'],item['locale'])
                    current=((lambda:reminder_blocked(incident,safety_waiting)) if reminder
                             else (lambda:incident))
                    job=asyncio.run_coroutine_threadsafe(announce(handler,item,samples,current), stream._asyncio_loop)
                    try:
                        delivered=job.result(35)
                    except Exception:
                        job.cancel()
                        raise
                except Exception:
                    # One sentence that could not be voiced must not end the
                    # conversation, the camera checks and every later reminder.
                    # The safety controller offers its prompt again and its
                    # timers still escalate. A reminder is retried below.
                    report('NOTICE_FAILED')
                    stopping.wait(1)
                if delivered:
                    dashboard.last_notice.note(item['text'])
                    if reminder: reminder_until=time.time()+30
                    speech.put(dict(kind='delivered',id=item['id'],reminder=reminder,incident=item.get('incident')))
                    report('NOTICE_DELIVERED')
                elif reminder and item.get('retries',0)<2:
                    # A higher-priority check or user interruption won playback.
                    reminders.again(dict(item,retries=item.get('retries',0)+1))
                    continue
                if reminder:
                    # Played, or given up for now. The observer keeps the record
                    # and offers it again within the minute if it was not played.
                    reminders.done(item,delivered)
        finally: abort()

    def watch_camera():
        previous=None
        while not stopping.wait(.1):
            state=health.snapshot()['state']
            if state!=previous:
                if state=='interrupted':
                    dashboard.frame=None
                    report('VIDEO_INTERRUPTED')
                elif state=='live' and previous in ('checking','interrupted'):
                    report('VIDEO_REVIEW_RESUMED')
                previous=state
            if (not health.warning_due() or dashboard.paused or dashboard.reading or incident
                    or not stream._asyncio_loop or not handler.connection or handler.playback_pending_frames
                    or handler.playback_until>time.monotonic() or not handler._response_done_event.is_set()):
                continue
            generation=health.generation
            try:
                locale=spoken_locale()
                text=spoken_warning(locale)
                audio=notice_samples(text,locale)
                def busy():
                    return (stopping.is_set() or dashboard.paused or dashboard.reading or incident
                            or generation!=health.generation or not health.warning_due())
                if not audio or busy():
                    continue
                # Low priority. Never interrupt an answer or claim reminder delivery.
                task=asyncio.run_coroutine_threadsafe(
                    announce(handler,dict(reminder=True),audio,busy),stream._asyncio_loop)
                if task.result(15):
                    health.warned_once(generation)
                    dashboard.last_notice.note(text)
                    report('VIDEO_WARNING_SPOKEN')
            except Exception:
                report('VIDEO_WARNING_FAILED')
            stopping.wait(1)

    def watch_coverage():
        """Say when fall checks are not covering the room. See monitoring_gaps.py."""
        coverage=Coverage()
        logged=None
        quiet=False
        quiet_checked=0.
        while not stopping.wait(1):
            now=time.monotonic()
            if now-quiet_checked>=60:
                quiet_checked=now
                quiet=quiet_hours()
            # Asleep by request is not a gap to announce. Neither is a wake in progress.
            off=dashboard.paused and not dashboard.quiet and not dashboard.restore_camera
            known=not (dashboard.paused or dashboard.reading or dashboard.searching or incident
                       or health.snapshot()['state']!='live' or now-last_review>10)
            coverage.update(off,view_uncertain if known else None)
            lasting=coverage.lasting()
            if lasting!=logged:
                # Logged even when nothing is said, such as during sleeping hours.
                report({'off':'COVERAGE_OFF','blocked':'COVERAGE_BLOCKED',None:'COVERAGE_RESTORED'}[lasting])
                logged=lasting
            kind=coverage.due(quiet)
            def busy():
                return bool(stopping.is_set() or incident or dashboard.reading or dashboard.searching
                            or dashboard.quiet or coverage.due(quiet)!=kind)
            if (not kind or busy() or not stream._asyncio_loop or not handler.connection
                    or handler.playback_pending_frames or handler.playback_until>time.monotonic()
                    or not handler._response_done_event.is_set()):
                continue
            try:
                locale=spoken_locale()
                text=coverage_message(kind,locale)
                audio=notice_samples(text,locale)
                if not audio or busy():
                    continue
                # Low priority, like the camera warning. Never interrupts an answer.
                task=asyncio.run_coroutine_threadsafe(
                    announce(handler,dict(reminder=True),audio,busy),stream._asyncio_loop)
                if task.result(20):
                    coverage.said(kind)
                    dashboard.last_notice.note(text)
                    report('COVERAGE_NOTICE_SPOKEN')
            except Exception:
                report('COVERAGE_NOTICE_FAILED')
                stopping.wait(5)

    def say_time_off():
        """After an unplanned stop, say once how long Ziggy was off. See status_voice.py."""
        if status_voice.off_since() is None:
            return
        attempts=0
        idle=0
        while not stopping.wait(1):
            if not stream._asyncio_loop or not handler.connection:
                continue
            def busy():
                return bool(stopping.is_set() or incident or dashboard.reading or dashboard.searching
                            or dashboard.quiet)
            if (busy() or handler.playback_pending_frames or handler.playback_until>time.monotonic()
                    or not handler._response_done_event.is_set()):
                idle=0
                continue
            # Wait for a few quiet seconds, so the greeting is not talked over.
            idle+=1
            if idle<status_voice.SETTLE:
                continue
            if quiet_hours():
                report('STATUS_BACK_QUIET')
                return
            off=status_voice.off_since()
            if off is None:
                return
            try:
                locale=spoken_locale()
                text=status_voice.message('back',locale,off)
                audio=notice_samples(text,locale)
                if not audio or busy():
                    continue
                task=asyncio.run_coroutine_threadsafe(
                    announce(handler,dict(reminder=True),audio,busy),stream._asyncio_loop)
                if task.result(25):
                    dashboard.last_notice.note(text)
                    report('STATUS_BACK_SPOKEN')
                    return
                idle=0
            except Exception:
                attempts+=1
                report('STATUS_BACK_FAILED')
                if attempts>=3:
                    return
                stopping.wait(5)

    def page_cue(locale,cancelled):
        if cancelled() or not dashboard.reading:
            return
        # Only when capture is still waiting. No announcement before a summary.
        text=say('page.closer',locale)
        try:
            epoch=handler.playback_epoch
            samples=notice_samples(text,locale)
            if cancelled() or not dashboard.reading:
                return
            async def speak_cue():
                if cancelled() or not dashboard.reading:
                    return
                await announce(handler,dict(reader_cue=True,epoch=epoch),samples,lambda:incident)
            asyncio.run_coroutine_threadsafe(speak_cue(),stream._asyncio_loop)
        except (OSError,RuntimeError,subprocess.SubprocessError):
            report('READER_CUE_UNAVAILABLE')

    dashboard.page_cue=page_cue
    if 'ZIGGY_READER_FD' in os.environ:
        from home_actions import read_requests
        sock = socket.socket(fileno=int(os.environ['ZIGGY_READER_FD']))
        def deliver():
            while not stopping.is_set():
                try:
                    message=replies.get(timeout=.25)
                except queue.Empty:
                    continue
                try:
                    write(sock, **message)
                except OSError:
                    return
                finally:
                    del message  # no reference to a photo while waiting for the next event
        threading.Thread(target=deliver,name='Home-messages',daemon=True).start()
        threading.Thread(target=read_requests, name='Page-reader', daemon=True,
                         args=(sock,dashboard,manager,robot,stopping,lambda:incident,handler,replies.put)).start()

    for job in (forward_controls,capture,receive,notices,watch_camera,watch_coverage,say_time_off):
        threading.Thread(target=job,daemon=True).start()
    if onboard:
        threading.Thread(target=robot.monitor_motion, name='Reachy-mode-changes', daemon=True,
                         args=(stopping,can_follow)).start()
    elif follow is not None:
        from follow import watch
        threading.Thread(target=watch, name='Local-speaker-follow', daemon=True,
                         args=(dashboard,stopping,can_follow,speaker_direction)).start()


def serve_ui(stream, dashboard):
    """Expose the official app's Talk view on this Mac only, on the same live session."""
    import uvicorn
    from reachy_mini.io.jsonrpc import JsonRpcError
    from dashboard import attach
    app = stream._settings_app
    attach(app, dashboard)
    from fastapi import Request, HTTPException
    import wake_recovery

    @app.get('/native/health')
    def native_health(request: Request):
        if request.headers.get('X-Ziggy-Probe')!='1' or 'origin' in request.headers:
            raise HTTPException(403)
        try:
            return wake_recovery.health(stream, dashboard, stream._robot.media)
        except (queue.Empty,RuntimeError,OSError,AttributeError):
            raise HTTPException(503)
    stream._init_settings_ui_if_needed()
    rpc = stream._rpc
    @rpc.method("native.ask")
    async def ask(params):
        text = params.get('text')
        if not isinstance(text, str) or not text.strip() or len(text)>1000 or not stream.handler.connection:
            raise JsonRpcError('Enter a question when connected.', reason='invalid_input')
        async def ask_on_stream():
            dashboard.delivery.activity('user_speech_started',stream.handler)
            stream._dispatch_transcript('user', text.strip(), True)
            await stream.handler.say(text.strip())
        await stream._run_on_stream_loop(ask_on_stream())
        return {'ok':True}
    def private_session(params):
        raise JsonRpcError('This trial uses local models only.', reason='local_only')
    # Keep the current local backend and manual download preferences intact.
    for name in ('backend.config','tool_spaces.add','tool_spaces.remove',
                 'profile_tools.save','profile_tools.reset','gestures.set_enabled'):
        rpc.register(name, private_session)
    server=uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=8770,
            access_log=False, log_level='warning', proxy_headers=False, server_header=False))
    thread=threading.Thread(target=server.run, name='Reachy-Talk',daemon=True)
    thread.start()
    deadline = time.monotonic()+5
    while not server.started:
        if not thread.is_alive() or time.monotonic()>deadline:
            server.should_exit=True
            raise RuntimeError('Reachy Talk page failed to start')
        time.sleep(.04)
    report('REACHY_TALK_READY')
    return server


def movement_manager(robot):
    from reachy_mini_conversation_app.moves import MovementManager, REST_ANTENNAS
    class ConversationMotion(MovementManager):
        def __init__(self, current_robot):
            super().__init__(current_robot=current_robot)
            # This SDK version seeds its queue with (0, 0). Its own normal
            # resting pose is offset from vertical to suppress motor chatter.
            head,_,base=self.state.last_primary_pose
            self.state.last_primary_pose=(head,REST_ANTENNAS,base)
            self._last_commanded_pose=(head.copy(),REST_ANTENNAS,base)
            self._listening_antennas=REST_ANTENNAS

        def set_head_tracking(self, enabled):
            if getattr(type(robot), 'onboard', False):
                robot.follow.enable(bool(enabled))
                return
            super().set_head_tracking(enabled)

        def _get_primary_pose(self,current_time):
            import numpy as np
            head,ears,base=super()._get_primary_pose(current_time)
            # The stock loop retains the final pose after a scripted move.
            # Only the active move should override a new local face target.
            if self.state.current_move is None:
                head=np.eye(4)
                ears=REST_ANTENNAS
                self.state.last_primary_pose=(head,ears,0.)
            return head,ears,base
    manager=ConversationMotion(current_robot=robot)
    # Keep the finite gestures, wake and sleep. Suppress the infinite idle move.
    manager.idle_inactivity_delay=float('inf')
    return manager


def launch(robot, folder, stopping, link, events):
    """Compose the stock app components with their transcript observers enabled."""
    from reachy_mini_conversation_app import app_lifecycle
    from reachy_mini_conversation_app.console import LocalStream
    from reachy_mini_conversation_app.huggingface_realtime import HuggingFaceRealtimeHandler
    from reachy_mini_conversation_app.tools.core_tools import ToolDependencies
    from reachy_mini_conversation_app.utils import setup_logger
    logger=setup_logger(False)
    robot.lock_level_motion()
    # False also means Reachy was already upright when the app reconnected.
    import voice_commands
    if not voice_commands.state():
        woke = app_lifecycle.wake_up_if_sleeping(robot,logger)
        if not woke and app_lifecycle._is_sleep_head_pose(robot.get_current_head_pose()):
            raise RuntimeError('Unable to wake Reachy')
    manager=movement_manager(robot)
    deps=ToolDependencies(reachy_mini=robot,movement_manager=manager,instance_path=folder,camera_enabled=True)
    handler=HuggingFaceRealtimeHandler(deps,instance_path=folder)
    from fastapi import FastAPI
    settings = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    stream=LocalStream(handler,robot,instance_path=folder,tool_deps=deps,settings_app=settings)
    if os.environ.get('NATIVE_ZIGGY_START_MUTED')=='1':
        stream._mic_muted=True
    robot.start_conversation_motion()
    if os.environ.get('NATIVE_ZIGGY_FOLLOW')=='0':
        robot.follow.enable(False)
    manager.start()
    server=dashboard=None
    requested={}
    def end_session(action,selection):
        if dashboard.reading or dashboard.searching or stopping.is_set():
            return False
        if (robot.follow.rest_phase in ('lowering','waking') or robot.follow.wake_pending
                or (robot.follow.rest_requested and robot.follow.rest_phase=='awake')):
            return False
        response=dashboard.request('standby',{})
        if not response.get('ok'):
            return False
        requested.update(kind=action,selection=selection,muted=bool(stream._mic_muted),
                         paused=response['data']['paused'] and not dashboard.restore_camera)
        stream._mic_muted=True
        threading.Timer(.35,stopping.set).start()
        return True
    try:
        from dashboard import Dashboard
        dashboard=Dashboard()
        dashboard.mic_muted=lambda:bool(stream._mic_muted)
        # The wired monitor starts only after mute and video choices are known.
        # Keep the Mac manager out of onboard tracking, even during playback.
        dashboard.follow=robot.follow
        dashboard.paused=dashboard.paused or os.environ.get('NATIVE_ZIGGY_PAUSED')=='1'
        dashboard.end_session=end_session
        from wake_recovery import remember_choices
        threading.Thread(target=remember_choices,args=(stream,dashboard,stopping),
                         daemon=True,name='session-choices').start()
        server=serve_ui(stream, dashboard)
        monitor(robot,stream,link,events,stopping,dashboard,manager)
        def stop_stream():
            stopping.wait()
            stream.close()
        threading.Thread(target=stop_stream,daemon=True).start()
        if not stopping.is_set():
            stream.launch()
    finally:
        stopping.set()
        if server: server.should_exit=True
        manager.stop(reset_to_neutral=False)
        robot.disable_wobbling()
        if robot.follow.handoff and dashboard is not None and not requested:
            # A brief phone session may come and go between launcher polls.
            # Reconnect through the normal owner check, retaining privacy choices.
            import session_controls
            session_controls.notify(kind='handoff',selection=session_controls.current(),
                                    muted=bool(stream._mic_muted),paused=dashboard.paused)
        if requested:
            import session_controls
            rested=False
            try:
                robot.release_page_pose(closing=True)
                if requested['kind']=='sleep':
                    if robot.follow.rest_phase!='resting':
                        robot.goto_sleep()
                    rested=app_lifecycle._is_sleep_head_pose(robot.get_current_head_pose())
            finally:
                session_controls.notify(**requested,rested=rested)
