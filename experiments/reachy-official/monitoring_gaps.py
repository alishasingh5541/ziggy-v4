"""Say aloud when fall checks are not really covering the room.

Two gaps look healthy from the outside. The camera can be off while Ziggy
is awake and talking. Or the camera can be on while every review says the
view is unusable: covered, facing a wall, or dark.

This module holds only the timing. It reads no picture. "Unusable" is the
vision model's own answer, or the existing no-detail check, as the observer
reports it with each review.
"""
import json
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from session_controls import VLM
from spoken_messages import code, say
import voice_commands as voice

OFF_AFTER = 600      # awake with the camera off for this long before it is said
BLOCKED_AFTER = 120  # every review unusable for this long before it is said
REPEAT = 3600        # say it again this often while it lasts

SENTENCES = {'off': 'gap.camera_off', 'blocked': 'gap.view_blocked', 'restored': 'gap.view_restored'}


def message(kind, locale):
    text = say(SENTENCES[kind], locale)
    # The camera can be turned back on by voice, so say how.
    return text + ' ' + voice.video_hint(code(locale)) if kind == 'off' else text


class Coverage:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.reason = None
        self.since = clock()
        self.announced = False
        self.last_said = None
        self.restored = False

    def update(self, off, uncertain):
        """off: awake with the camera off. uncertain: True, False, or None when unknown."""
        if off:
            reason = 'off'
        elif uncertain is None:
            # No fresh review, for example during a page read. Keep what was known.
            reason = self.reason if self.reason == 'blocked' else None
        else:
            reason = 'blocked' if uncertain else None
        if reason == self.reason:
            return
        # Good news is only worth saying if the bad news was said.
        self.restored = self.reason == 'blocked' and self.announced and reason is None
        self.reason = reason
        self.since = self.clock()
        self.announced = False
        self.last_said = None

    def lasting(self):
        """The gap, once it has lasted long enough to count. None before that."""
        if self.reason and self.clock() - self.since >= (OFF_AFTER if self.reason == 'off' else BLOCKED_AFTER):
            return self.reason
        return None

    def due(self, quiet=False):
        """What should be said now: 'off', 'blocked', 'restored' or None."""
        if quiet:
            # Nothing is said during the saved sleeping hours. A gap that is
            # still there at the wake time is said then.
            self.restored = False
            return None
        if self.restored:
            return 'restored'
        kind = self.lasting()
        if kind and (not self.announced or self.clock() - self.last_said >= REPEAT):
            return kind
        return None

    def said(self, kind):
        if kind == 'restored':
            self.restored = False
        elif kind == self.reason:
            self.announced = True
            self.last_said = self.clock()


def quiet_hours(folder=None, now=None):
    """True between the saved bedtime and wake time. False if either is not set."""
    try:
        path = Path(folder or os.environ.get('ZIGGY_DATA_DIR', VLM/'data'))/'care-profile.json'
        profile = json.loads(path.read_text())['profile']
        sleep, wake = profile.get('sleep'), profile.get('wake')
        if not sleep or not wake or sleep == wake:
            return False
        zone = ZoneInfo(profile.get('time_zone') or 'America/Los_Angeles')
        at = datetime.fromtimestamp(time.time() if now is None else now, zone).strftime('%H:%M')
        return (at >= sleep or at < wake) if sleep > wake else sleep <= at < wake
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False
