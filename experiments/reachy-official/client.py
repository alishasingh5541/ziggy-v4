"""Start Pollen's Conversation App in local mode on the wired Mac.

Use its own profile, tools, greeting, movement manager, playback and turn handling.
Use wired media and Reachy Mini’s onboard tracking and speech gestures.
"""
import hashlib
import os
from pathlib import Path
import math
import shutil
import signal
import sys
import tempfile
import threading
import time

HOST = '10.77.0.2'
SOCKET = 'ws://127.0.0.1:8765/v1/realtime'
PROFILE = 'user_personalities/Ziggy'
GREETING = "Hello, I'm Ziggy. I'm here to help you."
GREETING_PROMPT = f'Start the conversation by saying exactly this once, without adding anything: {GREETING}'


def companion_instructions():
    return (
        "You are Ziggy, a stationary Reachy Mini. Talk like a friendly person in the room. "
        "Use plain, everyday English by default. Answer in the user's language when they switch. Write spoken Hindi in Devanagari. "
        "Give a short direct answer, then pause. Follow their mood. Be playful when invited. "
        "Only teach a language if asked. Never imitate an accent or narrate a gesture. "
        "Use the camera when asked to look. Only use gestures when they fit the request. "
        "Never claim to walk, touch, retrieve an object or contact anyone. "
        "You can read and schedule one-time and repeating reminders. Changes require spoken confirmation. Never invent a successful change. "
        "Never say you changed your camera, voice or volume unless a tool did it. "
        "Do not give personal medical, tax or financial advice. Never suggest a drug, dose, "
        "or taking a scheduled medication for a symptom. Refer medication decisions to a "
        "clinician or pharmacist. Only read saved reminders on an explicit schedule request."
    )


def configure(instance, silero):
    from huggingface_hub import cached_assets_path
    from reachy_mini_conversation_app.audio.local_vad import _MODEL_REVISION, _MODEL_FILES
    from reachy_mini_conversation_app.config import (
        set_instance_path, set_custom_profile, get_hf_connection_selection, get_hf_direct_ws_url, config)
    from reachy_mini_conversation_app.profile_store import read_packaged_default_profile, write_profile
    from reachy_mini_conversation_app.profile_toolsets import (
        read_profile_default_tool_names, write_profile_tool_override)
    from reachy_mini_conversation_app.tools.core_tools import initialize_tools, get_tool_specs
    set_instance_path(instance)
    # Keep the stock tool set while using an ordinary companion profile.
    stock = read_packaged_default_profile()
    instructions = companion_instructions()
    # Recorded emotion packs require a separate download. Never advertise
    # an uninstalled tool or let failed lookups create an extra spoken turn.
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError
    from reachy_mini_conversation_app.dance_emotion_moves import EMOTIONS_DATASET
    tools = [t for t in stock.default_tools if '__' not in t]
    try:
        snapshot_download(EMOTIONS_DATASET,repo_type='dataset',local_files_only=True)
    except LocalEntryNotFoundError:
        tools = [t for t in tools if t not in ('play_emotion','stop_emotion')]
    write_profile(PROFILE, config.resolve_profile_dir(PROFILE), instructions,
                  tools, voice=stock.voice,
                  greeting=GREETING_PROMPT)
    set_custom_profile(PROFILE)
    if (get_hf_connection_selection().mode != 'local' or get_hf_direct_ws_url() != SOCKET
            or config.REACHY_MINI_CUSTOM_PROFILE != PROFILE or config.HF_TOKEN):
        raise RuntimeError('Local setup required')
    cache = cached_assets_path('reachy_mini_conversation_app', 'silero-vad', _MODEL_REVISION)
    for name, (_, expected) in _MODEL_FILES.items():
        src = silero / name
        if hashlib.sha256(src.read_bytes()).hexdigest() != expected:
            raise RuntimeError('Silero integrity check failed')
        shutil.copyfile(src, cache / name)
    # Private home trial. Use the built-in capabilities, with no external tool spaces.
    names = [t for t in read_profile_default_tool_names(PROFILE) if '__' not in t]
    write_profile_tool_override(PROFILE, names, instance)
    initialize_tools(instance, force=True)
    from reachy_mini_conversation_app.tools.volume_control import VolumeControl
    from speaking import guard_volume_tool
    guard_volume_tool(VolumeControl)
    if any('__' in spec['name'] for spec in get_tool_specs()):
        raise RuntimeError('Unexpected external tool')
    print("LOCAL_PROFILE_READY", flush=True)


class ReadingPose:
    """Legacy motion for offline comparison only. Never used by wired_robot."""
    def __init__(self, *args, **kwargs):
        from follow import SpeakerFollow
        self._pose_lock = threading.RLock()
        self.follow = SpeakerFollow()
        self._sent_follow_pose = None
        self._sent_ears = None
        self._sent_base = None
        self._speech_motion = None
        self._speech_enabled = True
        self._page_pose = None
        self._sleeping_thread = None
        self._antenna_start = None
        self._scan_fault = False
        self._scan_active = False
        self._accent_side = 1
        self._resume_speaker = False
        super().__init__(*args, **kwargs)
        # Production uses the SDK WebSocket cache. Offline devices can
        # instead provide individual measurements through the SDK method.
        from follow import HeadFeedback
        self._motion_feedback=(HeadFeedback(self.client) if hasattr(self,'client')
                               else lambda: self.get_current_head_pose())

    @staticmethod
    def _level():
        # SDK INIT_HEAD_POSE. Never carry forward a measured downward tilt.
        import numpy as np
        return np.eye(4)

    def lock_level_motion(self):
        # Call before the wake sequence, including when reconnecting.
        # If either command fails we must not start the movement manager.
        with self._pose_lock:
            self.follow.reset(pinned=True)
            self._sent_follow_pose = None
            self._sent_ears = self._sent_base = None
            self._speech_enabled=False
            self.quiet_motion()
            super().stop_head_tracking()
            super().disable_wobbling()

    def use_reachy_motion(self):
        """Run the SDK on this Mac before the limit, using the existing media path."""
        from native_motion import ReachyGaze,SpeechMotion,FaceStream
        # A missing gesture helper must not stop the microphone or visual checks.
        try:
            self.follow.use_gaze(ReachyGaze(self.media.camera))
        except (ImportError,AttributeError,ValueError,TypeError,RuntimeError,OSError):
            self.follow.use_gaze(None)
            print('SDK_GAZE_FALLBACK',flush=True)
        else:
            try:
                self.follow.use_stream(FaceStream(self.media.camera))
            except Exception as exc:
                print('SDK_TRACKER_STREAM_FALLBACK',type(exc).__name__,flush=True)
        try:
            rate=self.media.get_output_audio_samplerate()
            if rate<=0:
                raise ValueError('No playback rate')
            self._speech_motion=SpeechMotion(rate)
        except (ImportError,AttributeError,ValueError,TypeError,RuntimeError,OSError):
            self._speech_motion=None
            print('SDK_SWAY_UNAVAILABLE',flush=True)
        self.media.speech_motion=self._speech_motion

    def quiet_motion(self):
        # No asynchronous targets may survive a camera hold or interruption.
        with self._pose_lock:
            self._antenna_start=None
            if self._speech_motion is not None:
                self._speech_motion.clear()

    def start_conversation_motion(self):
        """Enable both axes only after checking the stationary upright reference."""
        if not self.follow.reference_level(self._motion_feedback):
            return False
        self.enable_wobbling()
        return self.follow.enable(True,horizontal_only=False)

    def acknowledge_speech(self):
        """Start one small head and antenna gesture for an ordinary reply."""
        with self._pose_lock:
            if (self._speech_enabled and self._page_pose is None and not self._scan_fault and self._sleeping_thread is None
                    and not self.follow.status()['fault']):
                self._antenna_start=time.monotonic()
                self._accent_side *= -1
                if self._speech_motion is not None:
                    try:
                        self._speech_motion.begin()
                    except Exception:
                        self._speech_motion=self.media.speech_motion=None
                        print('SDK_SWAY_UNAVAILABLE',flush=True)

    def set_target(self, head=None, antennas=None, body_yaw=None):
        with self._pose_lock:
            if self._page_pose is not None or self._scan_fault or self.follow.status()['fault']:
                return
            # Speaker output is processed by Reachy's tapper on the Mac. Only
            # this loop can apply its orientation to the current speaker aim.
            now=time.monotonic()
            accent=self._speech_motion.offset(now) if self._speech_motion else (0.,0.)
            if self._antenna_start is not None:
                elapsed=now-self._antenna_start
                if elapsed>=1.65:
                    self._antenna_start=None
                elif elapsed>=0:
                    if self._speech_motion is None:
                        envelope=math.sin(math.pi*elapsed/1.65)**2
                        accent=(3.2*envelope, self._accent_side*3.5*envelope)
                    if elapsed<.85 and antennas is not None and max(abs(a) for a in antennas)<math.radians(14):
                        if self._speech_motion is not None:
                            offset=self._speech_motion.antennas(elapsed)
                        else:
                            angle=math.radians(7)*math.sin(math.pi*elapsed/.85)**2
                            offset=(-angle,angle)
                        antennas=[a+d for a,d in zip(antennas,offset)]
            if head is not None:
                head=self.follow.pose(self._motion_feedback,native=head,accent=accent)
                if self.follow.status()['fault']:
                    return
                if self._sent_follow_pose is not None and (head==self._sent_follow_pose).all():
                    head=None
            # Keep an unchanged set point in the SDK. Do not chase encoder noise
            # with a new antenna command on every 100 Hz head tick.
            if antennas is not None:
                if len(antennas)!=2 or not all(math.isfinite(a) for a in antennas):
                    antennas=None
                elif self._sent_ears is not None and max(abs(a-b) for a,b in
                        zip(antennas,self._sent_ears)) < math.radians(.12):
                    antennas=None
            base=0. if body_yaw is not None and self._sent_base is None else None
            if head is None and antennas is None and base is None:
                return
            result=super().set_target(head=head,antennas=antennas,body_yaw=base)
            if head is not None:
                self._sent_follow_pose=head
            if antennas is not None:
                self._sent_ears=tuple(antennas)
            if base is not None:
                self._sent_base=base
            return result

    def set_target_head_pose(self, pose):
        return self.set_target(head=pose)

    def set_target_antenna_joint_positions(self, antennas):
        # Some SDK tools call this directly, bypassing the movement manager.
        return self.set_target(antennas=antennas)

    def set_target_body_yaw(self, body_yaw):
        return self.set_target(body_yaw=0.)

    def goto_target(self, head=None, antennas=None, duration=.5, method=None, body_yaw=0.):
        with self._pose_lock:
            if self._page_pose is not None or (self._scan_fault and self._sleeping_thread!=threading.get_ident()):
                return
            if self._sleeping_thread != threading.get_ident():
                if self.follow.status()['fault']:
                    return
                if head is not None and self.follow.direct(head,duration):
                    # The regular movement loop safely advances this target.
                    if antennas is not None:
                        super().set_target(head=None,antennas=antennas,body_yaw=None)
                        self._sent_ears=None
                    return
                if head is not None:
                    # Before calibration only the SDK wake path is available.
                    self.follow.reset(pinned=True)
                    self._sent_follow_pose = None
                head = self._level() if head is not None else None
                body_yaw = 0.
            options = {} if method is None else dict(method=method)
            self._sent_ears = self._sent_base = None
            return super().goto_target(head=head, antennas=antennas, duration=duration,
                                       body_yaw=body_yaw, **options)

    def goto_sleep(self):
        with self._pose_lock:
            if self._page_pose is not None:
                raise RuntimeError('Finish the camera task before sleeping.')
            self.lock_level_motion()
            self._sleeping_thread=threading.get_ident()
            try:
                return super().goto_sleep()
            finally:
                self._sleeping_thread=None

    def start_head_tracking(self, weight=1.0):
        # MovementManager uses 0 for a spoken turn and 1 to reacquire the
        # speaker. Apply it to the SDK on this side of the final pose check.
        with self._pose_lock:
            if self._page_pose is None and self._sleeping_thread is None:
                self.follow.tracking_weight(weight)

    def stop_head_tracking(self):
        with self._pose_lock:
            self.follow.reset()
            super().stop_head_tracking()

    def get_tracked_face(self, wait=True, timeout=5.):
        from reachy_mini.io.protocol import FaceTarget
        face=self.follow.tracked_face()
        if face is None:
            return FaceTarget()
        x,y,stamp=face
        return FaceTarget(detected=True,x=2*x-1,y=2*y-1,ts=stamp)

    def enable_wobbling(self):
        # Only the local scheduler may add speech gestures. The Pi would
        # otherwise modify a final command after it had passed the tilt check.
        with self._pose_lock:
            self._speech_enabled=True

    def disable_wobbling(self):
        with self._pose_lock:
            self._speech_enabled=False
            self.quiet_motion()
            super().disable_wobbling()

    def hold_page_pose(self):
        with self._pose_lock:
            if self._page_pose is not None:
                return
            self.quiet_motion()
            self._sent_follow_pose=None
            self._resume_speaker=self.follow.resume_after_capture()
            head=self.follow.hold()
            # Hold the last command, never a fresh twitch from a joint encoder.
            ears=self._sent_ears
            if ears is None:
                _,ears=self.get_current_joint_positions()
            self._page_pose=(head,list(ears),0.)
            if not self._scan_fault and not self.follow.status()['fault']:
                # Leave the framing intact. A fault permits camera-only reading
                # once stillness is confirmed, never an automatic motor retry.
                super().set_target(head=head,antennas=list(ears),body_yaw=0.)

    def held_off_center(self):
        """The camera sees the current speaker before a search can turn the head."""
        from follow import orientation
        with self._pose_lock:
            if self._page_pose is None:
                return False
            yaw,pitch,_=orientation(self._page_pose[0])
            return abs(yaw)>8 or abs(pitch)>8

    def prepare_scan(self,cancelled):
        """Ease from a speaker pose to level before a wide search. No snap to center."""
        import numpy as np
        end=time.monotonic()+6
        while not cancelled() and time.monotonic()<end:
            with self._pose_lock:
                if self._page_pose is None or self._scan_fault or self.follow.status()['fault']:
                    return False
                head,ears,base=self._page_pose
                if np.allclose(head,np.eye(4),atol=1e-6):
                    return True
                head=self.follow.pose(self._motion_feedback)
                if self.follow.status()['fault']:
                    return False
                super().set_target(head=head,antennas=ears,body_yaw=base)
                self._page_pose=(head,ears,base)
            time.sleep(.03)
        return False

    def wait_for_stillness(self,cancelled):
        """Require consecutive quiet motor samples before acquiring an image."""
        import numpy as np
        until=time.monotonic()+1.6
        previous=None
        quiet=0
        while time.monotonic()<until and not cancelled():
            time.sleep(.075)
            joints,ears=self.get_current_joint_positions()
            measured=np.asarray([*joints,*ears],dtype=float)
            if measured.size!=9 or not np.isfinite(measured).all():
                with self._pose_lock:
                    self._scan_fault=True
                    self.follow.stop_motion()
                print('ROOM_SCAN_STOPPED_FEEDBACK',flush=True)
                return False
            if previous is not None and abs(measured-previous).max()<.012:
                quiet+=1
                if quiet>=3:
                    return True
            else:
                quiet=0
            previous=measured
        return False

    def scan_to(self, view, cancelled):
        """Turn only while the physical head follows. Never increase downward tilt."""
        import math
        import numpy as np
        from follow import SEARCH_SIDE, YAW_RATE
        with self._pose_lock:
            if self._page_pose is None or self._scan_fault or self.follow.status()['fault']:
                return False
            start,ears,base=self._page_pose
            self._scan_active=True
        target={'left':SEARCH_SIDE,'right':-SEARCH_SIDE,'front':0.}[view]
        yaw=math.degrees(math.atan2(start[1,0],start[0,0]))
        direction=1 if target>yaw else -1
        def measured():
            return self.follow.scan_yaw(self._motion_feedback())
        def settled(goal,tolerance):
            quiet=self.wait_for_stillness(cancelled)
            if cancelled() or self.follow.status()['fault']:
                return False
            actual=measured()
            if abs(actual-goal)>tolerance:
                raise ValueError('settle_position')
            if not quiet:
                # A busy frame or a wait expiring with confirmed safe travel
                # abandons this view. The guarded return still runs.
                print('ROOM_SCAN_SETTLE_TIMEOUT',flush=True)
                return False
            return True
        reason='feedback'
        try:
            last=measured()
            if abs(last-yaw)>4.5:
                raise ValueError('start_position')
            stalled=0
            # Check progress before extending each side of the sweep.
            checkpoints=[x for x in (18.,30.) if direction*yaw<x<abs(target)]
            # A full sweep is bounded in both time and travel. Short ticks
            # give an incoming safety check priority over the search.
            end=time.monotonic()+abs(target-yaw)/YAW_RATE+4.
            while abs(target-yaw)>1e-6:
                if cancelled():
                    return False
                actual=measured()
                if direction*(actual-last)>.18:
                    last,stalled=actual,0
                lead=direction*(yaw-actual)
                if lead>1.8:
                    stalled+=1
                if stalled>17 or abs(lead)>5:
                    raise ValueError('stall' if stalled>17 else 'tracking_error')
                if time.monotonic()>end:
                    print('ROOM_SCAN_TRAVEL_TIMEOUT',flush=True)
                    return False
                goal=direction*checkpoints[0] if checkpoints else target
                step=min(.03*YAW_RATE,abs(goal-yaw),max(0.,4.2-lead))
                if step>1e-6:
                    yaw+=direction*step
                    theta=math.radians(yaw)
                    c,s=math.cos(theta),math.sin(theta)
                    head=np.eye(4)
                    head[:2,:2]=[[c,-s],[s,c]]
                    with self._pose_lock:
                        if self._page_pose is None or cancelled():
                            return False
                        super().set_target(head=head,antennas=ears,body_yaw=base)
                        self._page_pose=(head,ears,base)
                time.sleep(.03)
                if checkpoints and abs(yaw-goal)<1e-6:
                    if not settled(goal,4.5):
                        return False
                    checkpoints.pop(0)
                    stalled=0
            return settled(target,3 if view=='front' else 4.5)
        except Exception as exc:
            with self._pose_lock:
                self._scan_fault=True
                self.follow.stop_motion()
            if isinstance(exc,ValueError) and str(exc) in (
                    'start_position','settle_position','tracking_error','stall'):
                reason=str(exc)
            print('ROOM_SCAN_STOPPED_'+reason.upper(),flush=True)
            return False

    def release_page_pose(self, closing=False, stopping=lambda: False):
        with self._pose_lock:
            if self._page_pose is None:
                return
            off_center = abs(self._page_pose[0][1,0]) > 1e-6
        # A cancelled search can leave the head at the edge of a sweep.
        # After the reader has sent its reply, return at the same guarded
        # speed. The safety and audio threads never wait for this movement.
        if self._scan_active and off_center and not closing and not self._scan_fault:
            self.scan_to('front', lambda: stopping() or self._page_pose is None)
        with self._pose_lock:
            if self._page_pose is None:
                return
            if self._scan_active and abs(self._page_pose[0][1,0]) > 1e-6:
                # An aborted return must not hand a large step to idle motion.
                self._scan_fault = True
                self.follow.stop_motion()
            self._page_pose=None
            self._sent_follow_pose=None
            self._sent_ears=self._sent_base=None
            self.follow.reset(pinned=self._scan_active,release_camera=True)
            self._scan_active=False
            if self._resume_speaker and not closing and not stopping():
                self.follow.speech()
            self._resume_speaker=False


def wired_robot():
    from onboard import OnboardRobot
    from reachy_mini import ReachyMini
    from reachy_mini.media.media_manager import MediaBackend, MediaManager
    from reachy_mini.media.camera_constants import get_camera_specs_by_name

    class WiredMedia(MediaManager):
        last_notified = 0.
        last_mic = 0.

        def get_audio_sample(self):
            sample = super().get_audio_sample()
            # Silence is valid. We need delivery, never the user's words or volume.
            if sample is not None and sample.size:
                self.last_mic = time.monotonic()
            return sample

        def speaker_ready(self):
            from wired_video import Gst
            return bool(self.audio._audio_send_ready and self.audio._appsrc is not None
                        and self.audio._pipeline_record.get_state(0).state == Gst.State.PLAYING)
        def _init_webrtc(self, log_level, signalling_host, signalling_port,
                         camera_specs=None, daemon_url=''):
            from wired_video import open_call
            self.audio = self.camera = open_call(signalling_host, signalling_port,
                                                 camera_specs, log_level, daemon_url)

        def monitor_feed(self, report):
            from wired_video import Feed
            return Feed(self.camera, report)

        def document_burst(self,cancelled):
            from document_camera import capture
            return capture(self.camera,cancelled)

        def push_audio_sample(self, data):
            super().push_audio_sample(data)
            now=time.monotonic()
            if now-self.last_notified>1 and data.size and abs(data).max()>.002:
                print("Wired audio output",flush=True)
                self.last_notified=now

    class WiredReachy(OnboardRobot, ReachyMini):
        def _configure_mediamanager(self, media_backend, log_level):
            status = self.client.get_status()
            if status.no_media:
                raise RuntimeError('Reachy media unavailable')
            specs = getattr(status, 'camera_specs_name', '')
            # The normal SDK selects status.wlan_ip even if the daemon was
            # reached via Ethernet. Pin signalling to the same wired address.
            return WiredMedia(
                backend=MediaBackend.WEBRTC, log_level=log_level, signalling_host=HOST,
                camera_specs=get_camera_specs_by_name(specs) if specs else None,
                daemon_url=f'http://{HOST}:8000')
    return WiredReachy(host=HOST, connection_mode='network', media_backend='webrtc')


def wait_media(robot):
    import voice_commands
    deadline = time.monotonic() + 23
    # Audio and video share one wired call. During a quiet reconnect, don't
    # request an image or make a working camera a condition for voice wake.
    camera = voice_commands.state() or os.environ.get('NATIVE_ZIGGY_PAUSED')=='1'
    audio = False
    while time.monotonic() < deadline:
        if not camera:
            image = robot.media.get_frame()
            camera = image is not None and image.size > 0
        if not audio:
            sound = robot.media.get_audio_sample()
            audio = sound is not None and sound.size > 0
        if camera and audio:
            print('MEDIA_READY', flush=True)
            return
        time.sleep(.05)
    raise RuntimeError(f'Incomplete wired media: camera={camera}, mic={audio}')


def main():
    os.umask(0o077)
    from services import observer, launch, VLM
    from reachy_mini_conversation_app.main import start_import_warmup
    start_import_warmup()
    stopping = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.set())
    with tempfile.TemporaryDirectory(prefix='reachy-local-') as folder:
        configure(folder, Path(sys.argv[1]))
        if '--preflight' in sys.argv:
            from onboard import OnboardRobot
            from reachy_mini import ReachyMini
            assert OnboardRobot.onboard and hasattr(ReachyMini, 'get_tracked_face')
            return
        if '--media-check' in sys.argv:
            with wired_robot() as robot:
                wait_media(robot)
            return
        with observer(Path(os.environ.get('ZIGGY_DATA_DIR',VLM/'data'))) as (link,events):
            if stopping.is_set(): return
            with wired_robot() as robot:
                wait_media(robot)
                if not stopping.is_set():
                    launch(robot, folder, stopping, link, events)


if __name__ == '__main__':
    main()
