"""Native Ziggy background services. No microphone, speaker, web service or robot control."""
import json
import os
import socket
import sys
import threading
import time
from collections import deque
from pathlib import Path
from camera_health import GAP


def review_frames(batch, incident):
    """Avoid paying for the same unchanged view a dozen times after a reply.

    Some camera feeds repeat the same encoded image. Only compact a wholly
    identical, uninterrupted, post-acknowledgment window. Keep both endpoints
    and at least four samples. Even a single changed pixel encoding, different
    camera direction, missing sample or intervening reply keeps the full batch.
    The model still checks the scene. Identical images never mean "safe".
    """
    if (len(batch)<=4 or incident.get('state')!='resolved' or incident.get('simulated')
            or incident.get('cleared_through') is None
            or batch[0].captured_at<=incident['cleared_through']):
        return batch
    first=batch[0]
    if first.camera_view=='moving' or any(
            f.frame!=first.frame or f.camera_view!=first.camera_view
            or not 0<f.captured_at-prev.captured_at<=.85
            for prev,f in zip(batch,batch[1:])):
        return batch
    # Preserve short intervals within the two-second visual continuity limit.
    for count in range(4,len(batch)):
        selected=[batch[round(i*(len(batch)-1)/(count-1))] for i in range(count)]
        if all(b.captured_at-a.captured_at<=1.75 for a,b in zip(selected,selected[1:])):
            return selected
    return batch


class PagePause:
    """Gate only new visual samples. Help, pending incidents and reminders stay live."""
    LIMIT = 8.0
    RESUME_GAP = 3.0  # collect a fresh visual review before allowing a new pause

    def __init__(self):
        self.key = None
        self.until = 0.

    def start(self, key, now):
        if self.until and now < self.until + self.RESUME_GAP:
            return False
        self.key = key
        self.until = now + self.LIMIT
        return True

    def finish(self, key, now):
        if key == self.key:
            # Let the person put down the page. Never extend the deadline.
            self.until = min(self.until, now + 1.5)

    def remaining(self, now):
        return max(0., self.until - now)


def serve(link, vlm):
    os.chdir(vlm)
    sys.path.insert(0,str(vlm))
    os.environ['HF_HOME']=str(vlm/'models/huggingface')
    import app
    import companion
    from voice_commands import direct_help, reassurance
    from dashboard import control
    safety = app.safety
    lock = threading.Lock()

    def send(kind, **payload):
        with lock:
            link.sendall((json.dumps(dict(kind=kind, **payload))+'\n').encode())

    app.load_model(app.LoadRequest(model=os.environ.get('ZIGGY_VISION','gemma12'), mode='single'))
    until = time.monotonic()+110
    while app.state['phase'] == 'loading' and time.monotonic()<until:
        time.sleep(.1)
    if app.state['phase'] != 'ready':
        raise RuntimeError('Ziggy observer not ready')
    import voice_commands
    safety.enable(os.environ.get("NATIVE_ZIGGY_PAUSED")!="1" and
                  not (voice_commands.state() or voice_commands.resume_video()))
    from wake_recovery import restore_incident, save_state
    from native_voice.prompts import spoken as spoken_prompt
    restore_incident(safety)
    send('ready')
    if app.care.recovered:
        # The saved profile was unreadable. An older copy, or none, is in use.
        print('LOCAL_PROFILE_RECOVERED' if app.care.recovered=='previous' else 'LOCAL_PROFILE_RESET',flush=True)
    stopping = threading.Event()
    frames = deque(maxlen=12)
    page_pause = PagePause()
    frame_lock = threading.Lock()
    last = None
    pending = None
    last_review = None
    last_reminder = 0
    schedule_fault = False
    scheduler_tick = 0
    in_flight = None

    page_slot=threading.Lock()
    waiting_for_view=threading.Event()
    from pydantic import Field
    from document_camera import MAX_BYTES
    class DocumentInspection(companion.Inspection):
        frame: str = Field(max_length=4*((MAX_BYTES+2)//3)+23)
        focused: bool = False

    def page_photo(body):
        # Keep the entire selected frame. Only the older preview path
        # still needs a check for a visible page before handing it off.
        from page_reader import decode_photo,has_detail
        if (app.safety_active() or not safety.enabled or not -1<=time.time()-body.captured_at<=5
                or not body.frame.startswith(('data:image/jpeg;base64,','data:image/png;base64,'))):
            raise ValueError('Interrupted or stale photo')
        image=decode_photo(body.frame.split(',',1)[1])
        if not body.focused and not has_detail(image):
            print('PAGE_WAITING_FOR_VIEW',flush=True)
            return dict(issue='no_text',text='')
        if app.safety_active() or not safety.enabled:
            raise ValueError('Interrupted during capture')
        print('PAGE_PHOTO_READY',flush=True)
        return dict(issue='photo',photo=body.frame.split(',',1)[1],captured_at=body.captured_at)

    def read_page(data):
        import asyncio
        try:
            schema=DocumentInspection if data['body'].get('task')=='document' else companion.Inspection
            body=schema(**data['body'])
            if body.task=='find':
                waiting_for_view.set()
            end=time.monotonic()+4
            while True:
                try:
                    if body.task=='find' and (in_flight or app.state['phase']=='running'):
                        if stopping.wait(.03) or time.monotonic()>=end or app.safety_active():
                            raise TimeoutError
                        continue
                    if body.task=='document':
                        result=page_photo(body)
                    else:
                        result=asyncio.run(app.inspect_companion_view(body))
                    break
                except app.HTTPException as e:
                    if body.task!='find' or e.status_code!=409 or time.monotonic()>=end or app.safety_active():
                        raise
                    time.sleep(.03)
            send('control',key=data['key'],ok=True,data={k:result[k] for k in
                 ('text','issue','status','photo','captured_at') if k in result})
        except Exception:
            send('control',key=data['key'],ok=False)
        finally:
            waiting_for_view.clear()
            page_slot.release()

    def receive():
        nonlocal pending
        try:
            with link.makefile('rb') as incoming:
                for line in incoming:
                    data = json.loads(line)
                    if data['kind']=='page_focus':
                        # The deadline belongs to the observer. A stuck reader,
                        # lost socket reply or long readback cannot prolong it.
                        with frame_lock:
                            now=time.monotonic()
                            if data.get('done'):
                                page_pause.finish(data['key'],now)
                            elif (safety.enabled and not app.safety_active() and
                                  data['expires']>now and page_pause.start(data['key'],now)):
                                frames.clear()
                    elif data['kind']=='control':
                        try:
                            if data['expires'] < time.monotonic():
                                raise ValueError('Expired request')
                            if data['action']=='read_page':
                                if not safety.enabled or app.safety_active() or not page_slot.acquire(blocking=False):
                                    raise ValueError('Document read unavailable')
                                threading.Thread(target=read_page,args=(data,),daemon=True).start()
                                continue
                            if data['action']=='standby':
                                with safety.lock:
                                    if app.safety_active() or page_slot.locked():
                                        raise ValueError('Check or inspection is active')
                                    result={'paused':not safety.enabled}
                                    safety.enable(False)
                            else:
                                result = control(app, data['action'], data['body'])
                            changed = data['action'] in ('monitor','standby')
                            if changed:
                                with frame_lock:
                                    page_pause.until=0.
                                    frames.clear()
                            elif data['action']=='status':
                                result['page_pause_seconds']=round(page_pause.remaining(time.monotonic()),2)
                                result['scheduler_tick']=scheduler_tick
                            send('control', key=data['key'], ok=True, data=result,
                                 monitor=safety.enabled if changed else None)
                        except Exception:
                            # Invalid input must not shut down safety monitoring.
                            send('control', key=data['key'], ok=False)
                    elif (data['kind']=='frame' and safety.enabled
                          and data['sample']['captured_at']>=safety.enabled_at):
                        with frame_lock:
                            if not page_pause.remaining(time.monotonic()):
                                sample=app.TimedFrame(**data['sample'])
                                if not -1 <= time.time()-sample.captured_at < GAP:
                                    continue
                                if frames:
                                    delta=sample.captured_at-frames[-1].captured_at
                                    if delta<=0:
                                        continue
                                    if delta>=GAP or data.get('discontinuity'):
                                        # Never infer a descent across a camera outage.
                                        # Only the image buffer resets. Preserve the incident.
                                        frames.clear()
                                frames.append(sample)
                    elif data['kind']=='delivered':
                        if data.get('reminder'):
                            app.care.mark_spoken(data['id'])
                        elif data['id']==pending:
                            safety.delivered(data['incident'],data['id'])
                    elif data['kind']=='spoken':
                        text=data['text']
                        incident=safety.snapshot()['incident']
                        if (incident and incident['state']!='resolved' and
                                data.get('incident')==incident['id'] and data['start']>=incident['start']):
                            answer=app.immediate_safety_verdict(text)
                            if reassurance(text): answer='okay'
                            if direct_help(text): answer='help'
                            if incident['state']=='alert' and answer=='help':
                                continue
                            if answer in ('okay','help'):
                                safety.spoken_verdict(incident['id'],answer,text,
                                    is_reassurance=reassurance,
                                    captured_at=data['start'],ended_at=data['end'])
                        elif (not data.get('incident') and direct_help(text)
                                and data['start']<=data['end']<=time.time()):
                            # A camera check can open mid-utterance. Escalate that
                            # same incident, but never replay a cleared request or
                            # apply an old utterance to a later check-in.
                            with safety.lock:
                                current=safety.incident or {}
                                if (current.get('state')!='alert'
                                        and data['start']>=current.get('resolved_at',0)
                                        and data['end']>=current.get('start',0)):
                                    safety.voice_help(text)
                        if app.care.spoken_reminder:
                            app.care.acknowledge_spoken(text,data['start'])
        finally:
            stopping.set()

    threading.Thread(target=receive,daemon=True).start()
    try:
        while not stopping.wait(.1):
            snapshot=safety.snapshot()
            i=snapshot['incident'] or {}
            active=i.get('state') in ('checking','alert')
            # A question is being asked or its reply window is open. Outside
            # that window an open incident must not hold back a reminder.
            waiting=active and bool(i.get('awaiting_response') or i.get('announcement'))
            now=time.monotonic()
            token=(i.get('id'),i.get('state'),i.get('announcement_id'),waiting)
            if token!=last:
                save_state('session-check', identity=i.get('id') if active else None,
                           status=i.get('state'), attempt=i.get('attempt'),
                           level=i.get('check_in_level'), simulated=i.get('simulated',False))
                if active:
                    with frame_lock:
                        page_pause.until=0.
                last=token
                send('incident', id=i.get('id') if active else None, state=i.get('state'), waiting=waiting)
            if active and i.get('announcement') and pending!=i['announcement_id']:
                pending=i['announcement_id']
                # The controller keeps one English wording. Speak it in the
                # language the person chose for spoken reminders.
                text,locale=spoken_prompt(i['announcement'],app.care.profile.reminder_locale)
                send('prompt',id=pending,incident=i['id'],text=text,locale=locale)
            if now-last_reminder>5:
                last_reminder=now
                # Keep the schedule clock running during a question. A reminder
                # that comes due meanwhile is then caught up, not dropped.
                try:
                    rows=app.care.due(paused=waiting,track=True)
                    schedule_fault=False
                except (OSError,ValueError,KeyError):
                    # A schedule that cannot be read must not end fall checks.
                    rows=[]
                    if not schedule_fault:
                        print('REMINDER_CHECK_FAILED',flush=True)
                    schedule_fault=True
                for row in rows:
                    send('prompt',id=row['id'], text=row['text'],locale=row['locale'],reminder=True)
            scheduler_tick=time.monotonic()
            if in_flight is not None:
                if app.state['phase']=='running':
                    if now-in_flight>22:
                        raise TimeoutError('Visual review stalled')
                    continue
                if app.state['phase']=='error':
                    send('review_error')
                else:
                    trace=(app.state.get('result') or {}).get('safety_trace',{})
                    # "View uncertain" is the model's answer, or the no-detail
                    # check, for a picture that cannot show a person.
                    send('reviewed',disposition=trace.get('disposition'),
                         frame_times=trace.get('frame_times',[]),
                         uncertain=safety.health=='view uncertain')
                in_flight=None
            if safety.enabled and app.state['phase']!='running' and not waiting_for_view.is_set():
                with frame_lock:
                    if frames and time.time()-frames[-1].captured_at>=GAP:
                        frames.clear()
                    if len(frames)<4 or page_pause.remaining(now) or last_review==frames[-1].captured_at:
                        continue
                    batch=list(frames)
                    frames.clear()
                    frames.append(batch[-1])
                    last_review=batch[-1].captured_at
                try:
                    app.safety_review(app.SafetyFrames(frames=review_frames(batch,i)))
                    in_flight=now
                except app.HTTPException as exc:
                    if exc.status_code != 409:
                        raise
                    # A handwriting pass acquired the MLX worker in between.
                    # Always retry with fresh frames instead of stopping the observer.
    finally:
        safety.enable(False)


if __name__=='__main__':
    with socket.socket(fileno=int(sys.argv[1])) as sock:
        serve(sock,Path(sys.argv[2]))
