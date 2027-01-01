"""Native Ziggy controls for the single live Reachy stream, bound to this Mac."""
import json
import queue
import secrets
import threading
import time
from pathlib import Path

from run import HERE, VLM


def page():
    # Share the original Native Ziggy layout and typography, without loading
    # the browser media drivers or creating a second camera / audio session.
    base = (VLM/'index.html').read_text()
    head = base.split('</style>', 1)[0]
    header = base.split('<body>', 1)[1].split('<main>', 1)[0]
    return (head + '</style></head><body>' + header + (HERE/'dashboard.html').read_text())


def control(app, action, body):
    """A narrow allowlist in the existing observer process, which owns care and alarms."""
    from reminder_changes import commit, schedule_view
    # Voice actions are only reachable via the local socket, never HTTP.
    if action=='voice_distress':
        heard=body['heard']
        if type(heard) not in (float,int) or not 0<=time.time()-heard<8:
            raise ValueError('Expired speech decision')
        with app.safety.lock:
            current=app.safety.incident or {}
            if current.get('state')=='alert':
                return {'status':'active'}
            if heard<=current.get('resolved_at',0):
                raise ValueError('Speech predates a cleared incident')
            # The observer owns the announcement and state. Only its existing
            # local simulation is available. Never store the overheard words.
            app.safety.voice_help(None)
            return {'status':'raised'}
    if action=='voice_okay':
        # The model read an answer as "I'm okay". The safety controller decides.
        heard=body['heard']
        if type(heard) not in (float,int) or type(body['incident'])!=str:
            raise ValueError('Invalid speech decision')
        return {'cleared':app.safety.judged_okay(body['incident'],heard)}
    if action=='voice_reminder_detail':
        # Only what was already announced without its name, and only on request.
        return {'reminders':app.care.private_details(recent=body.get('recent') is True)}
    if action=='voice_schedule':
        if app.safety_active():raise ValueError
        return schedule_view(app)
    if action=='voice_commit':
        return commit(app,body)
    if action == 'status':
        return {**app.safety.snapshot(),'profile_revision':schedule_view(app)['revision']}
    if action == 'settings':
        with app.care.lock:
            return {**app.care_status(), 'gemini':app.gemini_status()['enabled'],
                    'profile_revision':schedule_view(app)['revision']}
    if action == 'gemini':
        return {'gemini': app.gemini_toggle(app.CloudSwitch(enabled=body['enabled']))['enabled']}
    if action == 'profile':
        with app.safety.lock,app.care.lock:
            expected=body.pop('profile_revision',None)
            if expected and expected!=schedule_view(app)['revision']:
                raise ValueError('The profile changed')
            return {**app.care_save(app.CareSave(**body)),'profile_revision':schedule_view(app)['revision']}
    if action in ('okay', 'help', 'acknowledge'):
        return app.safety_action(app.SafetyAction(incident_id=body['incident_id'], action=action))
    if action in ('simulate', 'monitor') and not app.safety_active():
        if action == 'simulate' and app.safety.snapshot()['enabled']:
            return app.safety_simulate()
        if action == 'monitor' and type(body.get('enabled')) is bool:
            return app.safety.enable(body['enabled'])
    raise ValueError('Unavailable control')


class Dashboard:
    def __init__(self):
        self.outbox = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._requests = {}
        self.frame = None
        self.camera_health = None
        self.follow = None
        self.paused = False
        self.reading = False
        self.reader_stage = None
        self.document_burst = None
        self._photo = None
        self._expiry = None
        self.page_cue = None
        self.page_audio = None
        self.waiting = None
        self.volume = None
        from speaking import LastSaid
        # Reminders, safety questions and notices. The replies of the
        # conversation are kept by the speech process.
        self.last_notice = LastSaid()
        self.searching = False
        self.end_session = None
        self.changing = threading.Lock()
        import voice_commands
        from reminder_changes import Readback
        self.quiet=voice_commands.state()
        self.restore_camera=voice_commands.resume_video()
        self.paused=self.quiet or self.restore_camera
        self.voice_lock=threading.Lock()
        self.rest_control=None
        self.mic_muted=lambda:False
        self.delivery=Readback()

    def _resume_camera(self):
        # A wake must never unpause a camera the resident had turned off.
        import voice_commands
        if self.quiet or not self.restore_camera:
            return
        try:
            if not self.request('monitor',{'enabled':True},timeout=2).get('ok'):
                raise queue.Empty
        except (OSError,queue.Empty):
            print('VOICE_VIDEO_RESTORE_FAILED',flush=True)
        finally:
            self.restore_camera=False
            voice_commands.set_state(False)

    def awake(self):
        with self.voice_lock:
            self._resume_camera()

    def motion_failed(self):
        # Never start the camera on an unverified wake. Allow a manual
        # decision instead of latching the dashboard in a transition.
        import voice_commands
        with self.voice_lock:
            if self.restore_camera and not self.quiet:
                self.restore_camera=False
                voice_commands.set_state(False)
                print('VOICE_VIDEO_RESTORE_FAILED',flush=True)

    def manual_monitor(self,body):
        with self.voice_lock:
            if self.quiet or self.restore_camera:
                return {'ok':False}
            return self.request('monitor',body)

    def _voice_mode(self,quiet,active):
        import voice_commands
        if type(quiet)!=bool or self.changing.locked():
            return None
        if quiet and (active or self.mic_muted() or self.reading or self.searching):
            return None
        if quiet==self.quiet:
            return {'ok':True}
        if quiet:
            # One atomic operation on the observer. An active safety check
            # or camera hold must win any race with the spoken sleep command.
            paused=self.request('standby',{},timeout=2)
            if not paused.get('ok'):
                return None
            self.restore_camera=self.restore_camera or not paused['data']['paused']
            self.frame=None
            self.clear_photo()
        self.delivery.cancel()
        self.quiet=quiet
        voice_commands.set_state(quiet,resume_video=self.restore_camera)
        print('VOICE_STANDBY_ACCEPTED' if quiet else 'VOICE_WAKE_ACCEPTED',flush=True)
        if self.rest_control:
            if not self.rest_control(quiet):
                # Speech and help stay available even if the motors fault.
                if not quiet:
                    self.restore_camera=False
                    voice_commands.set_state(False)
                return {'ok':True,'motion_unavailable':True}
        elif not quiet:
            self._resume_camera()
        return {'ok':True}

    def voice_control(self,action,body,active):
        if action=='voice_mode':
            with self.voice_lock:
                return self._voice_mode(body.get('quiet'),active)
        if action in ('voice_distress','voice_okay'):
            if self.mic_muted():return None
            event=self.request(action,body,timeout=2)
            return event.get('data') if event.get('ok') else None
        if action=='voice_status':
            # Read-only, from this process. Nothing here asks the observer.
            camera=self.camera_health.snapshot()['state'] if self.camera_health is not None else None
            return {'video':not self.paused,'camera':camera,'standby':self.quiet}
        if action=='voice_last':
            return self.last_notice.get() or {}
        if action=='voice_volume':
            if self.volume is None or body.get('change') not in ('louder','quieter'):
                return None
            return self.volume(body['change'])
        if action=='voice_reminder_detail':
            # Also in standby, where reminders are still announced.
            if active:return None
            result=self.request(action,body,timeout=3)
            return result.get('data') if result.get('ok') else None
        if action=='voice_video':
            # Only the direction that restores fall checks. Turning them off
            # by voice stays with "Ziggy, go to sleep".
            with self.voice_lock:
                if (body.get('enabled') is not True or active or self.quiet or self.restore_camera
                        or self.changing.locked()):
                    return None
                if not self.paused:
                    return {'ok':True,'already':True}
                return {'ok':True} if self.request('monitor',{'enabled':True},timeout=3).get('ok') else None
        if active or self.quiet:return None
        if action=='voice_readback':
            self.delivery.start(body['token'])
            return {'ok':True}
        if action=='voice_commit':
            if not self.delivery.consume(body.get('token')):return None
        elif action!='voice_schedule':
            return None
        result=self.request(action,body,timeout=3)
        return result.get('data') if result.get('ok') else None

    def show_photo(self, encoded, source):
        import base64
        image=base64.b64decode(encoded,validate=True)
        details=dict(source=source['source_size'],size=source['page_size'],
                     burst=source['burst'],id=secrets.token_hex(8))
        with self._lock:
            if self.paused:
                return
            if self._expiry:
                self._expiry.cancel()
            self._photo=(details,image)
            self._expiry=threading.Timer(30,self.clear_photo,(details['id'],))
            self._expiry.daemon=True
            self._expiry.start()

    def clear_photo(self, key=None):
        with self._lock:
            if key and (not self._photo or key!=self._photo[0]['id']):
                return
            self._photo=None
            if self._expiry:
                self._expiry.cancel()
                self._expiry=None

    def photo(self):
        with self._lock:
            return None if self.paused else self._photo

    def request(self, action, body, timeout=4, cancelled=None):
        key = secrets.token_hex(12)
        result = queue.Queue(maxsize=1)
        with self._lock:
            self._requests[key] = result
        try:
            self.outbox.put(dict(kind='control', key=key, action=action, body=body, expires=time.monotonic()+3))
            if cancelled is None:
                return result.get(timeout=timeout)
            deadline = time.monotonic()+timeout
            while not cancelled() and time.monotonic()<deadline:
                try:
                    return result.get(timeout=.05)
                except queue.Empty:
                    continue
            raise queue.Empty
        finally:
            with self._lock:
                self._requests.pop(key, None)

    def receive(self, event):
        if event.get('monitor') is not None:
            self.paused = not event['monitor']
            self.frame = None
            self.clear_photo()
            if self.follow is not None:
                self.follow.reset()
        with self._lock:
            reply = self._requests.get(event['key'])
        if reply is not None:
            reply.put_nowait(event)


def attach(app, dashboard):
    from fastapi import Request, HTTPException
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import Response, HTMLResponse
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1','localhost'])
    local = {'http://127.0.0.1:8770', 'http://localhost:8770'}
    privacy = {'Cache-Control':'no-store', 'X-Frame-Options':'DENY',
               'Cross-Origin-Resource-Policy':'same-origin', 'Referrer-Policy':'no-referrer'}

    class LocalRPC:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope['type'] == 'websocket':
                headers = dict(scope.get('headers', []))
                origin = headers.get(b'origin', b'').decode('latin1')
                host = headers.get(b'host', b'').decode('latin1')
                if origin not in local or origin != 'http://' + host:
                    await send({'type':'websocket.close', 'code':1008})
                    return
            await self.app(scope, receive, send)
    app.add_middleware(LocalRPC)

    @app.get('/record-room')
    def native_page():
        return HTMLResponse(page(), headers=privacy)

    @app.get('/native/preview')
    def preview():
        frame = dashboard.frame
        if dashboard.paused or not frame or time.monotonic()-frame[0]>2:
            return Response(status_code=204, headers=privacy)
        return Response(frame[1], media_type='image/jpeg', headers=privacy)

    @app.post('/native/control')
    async def post(request: Request):
        if (request.headers.get('origin') not in local
                or request.headers.get('origin') != 'http://' + request.headers.get('host', '')
                or request.headers.get('content-type','').split(';')[0] != 'application/json'):
            raise HTTPException(403)
        try:
            data = await request.body()
            if len(data) > 16000:
                raise ValueError
            params = json.loads(data)
            action = params.pop('action')
            if action=='document_preview':
                photo=dashboard.photo()
                if photo and params.get('id')==photo[0]['id']:
                    mime='image/png' if photo[1].startswith(b'\x89PNG') else 'image/jpeg'
                    return Response(photo[1],media_type=mime,headers=privacy)
                return Response(status_code=204,headers=privacy)
            if action=='wake_voice':
                try:
                    result=await run_in_threadpool(dashboard.voice_control,'voice_mode',{'quiet':False},False)
                    if not result:raise HTTPException(409)
                except (OSError,queue.Empty):
                    raise HTTPException(503)
                return Response(json.dumps(result),media_type='application/json',headers=privacy)
            if action == 'follow':
                enabled = params.get('enabled')
                horizontal_only = params.get('horizontal_only', False)
                if type(enabled) is not bool or type(horizontal_only) is not bool:
                    raise ValueError
                if (dashboard.follow is None or (enabled and
                        (dashboard.changing.locked() or dashboard.quiet or dashboard.paused or dashboard.reading
                         or dashboard.searching)) or not dashboard.follow.enable(
                             enabled, horizontal_only=horizontal_only)):
                    raise HTTPException(409)
                return Response(json.dumps(dashboard.follow.status()), media_type='application/json', headers=privacy)
            if action in ('sleep','apply_models'):
                import session_controls
                selection=(session_controls.validate(params.get('models')) if action=='apply_models'
                           else session_controls.current())
                if dashboard.end_session is None or not dashboard.changing.acquire(blocking=False):
                    raise HTTPException(409)
                try:
                    result=await run_in_threadpool(dashboard.end_session,action,selection)
                    if not result:raise HTTPException(409)
                except (queue.Empty,HTTPException):
                    dashboard.changing.release()
                    raise HTTPException(409)
                return Response('{}',media_type='application/json',headers=privacy)
            if action not in ('status','settings','gemini','monitor','profile','okay','help','acknowledge','simulate'):
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            raise HTTPException(400)
        try:
            if action=='monitor':
                event = await run_in_threadpool(dashboard.manual_monitor, params)
            else:
                event = await run_in_threadpool(dashboard.request, action, params)
        except queue.Empty:
            raise HTTPException(503)
        if not event.get('ok'):
            raise HTTPException(409)
        if action=='settings':
            import session_controls
            event['data'].update(choices=session_controls.choices(),models=session_controls.current())
        if action == 'status':
            if dashboard.camera_health is not None:
                event['data']['camera'] = dashboard.camera_health.snapshot()
            event['data']['follow'] = dashboard.follow.status() if dashboard.follow is not None else None
            event['data']['voice_standby']=dashboard.quiet
            event['data']['reading'] = dashboard.reading
            event['data']['reader_stage'] = dashboard.reader_stage
            photo=dashboard.photo()
            event['data']['document_preview']=photo[0] if photo else None
            event['data']['searching'] = dashboard.searching
        return Response(json.dumps(event['data']), media_type='application/json', headers=privacy)
