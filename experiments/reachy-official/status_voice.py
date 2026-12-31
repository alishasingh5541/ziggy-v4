"""Say when Ziggy has stopped working, and how long it was off.

The robot's speaker can only be reached through a running session. When
the session is down, the launcher is the only part still alive, and this
Mac's own speaker is the only way it can be heard. So there are two halves:

- While the session is down, the launcher says so on the Mac's speaker.
- Once a session is back, the robot itself says how long Ziggy was off.

Best effort. A muted Mac, or a Mac in another room, is not heard. A Mac
that is asleep or has no power says nothing at all. Nothing is said during
the sleeping hours saved in the profile.
"""
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from monitoring_gaps import quiet_hours

TOGGLE = 'ZIGGY_STATUS_VOICE'    # '0' turns the Mac's voice off, '1' turns it on without --login
OFF_SINCE = 'ZIGGY_OFF_SINCE'    # given to the next session: when the stop began, in epoch seconds

ROBOT_GRACE = 180    # the robot must stay out of reach this long before it is said
STILL_AFTER = 300    # the first "still not working" follows the first notice by this much
STILL_EVERY = 1800   # the next one follows by this much, and the gap then doubles each time
STILL_MAX = 14400    # up to this, so a robot left switched off is not announced all day
SHORTEST = 20        # a stop shorter than this is not worth mentioning afterwards
SETTLE = 4           # quiet seconds the robot waits after its greeting before saying it

# The voice to use for each language, and the region to look in if it is not installed.
VOICES = {'en': ('Samantha', 'en_US'), 'es': ('Mónica', 'es_ES'), 'hi': ('Lekha', 'hi_IN')}

MESSAGES = {
    # The first three are said by the Mac, so they speak about Ziggy.
    'fault': {
        'en': ('Ziggy is not working right now and is trying to restart. '
               'Until Ziggy says it is back, it is not checking for falls or giving reminders.'),
        'es': ('Ziggy no está funcionando ahora y está intentando reiniciarse. '
               'Hasta que Ziggy diga que ha vuelto, no está atento a las caídas ni da recordatorios.'),
        'hi': ('ज़िगी अभी काम नहीं कर रहा है और फिर से चालू होने की कोशिश कर रहा है। '
               'जब तक ज़िगी न कहे कि वह वापस आ गया है, वह गिरने पर नज़र नहीं रख रहा और रिमाइंडर नहीं दे रहा।')},
    'robot': {
        'en': ('Ziggy cannot reach the robot. '
               'The robot may be switched off, or its cable may be unplugged. '
               'Until Ziggy says it is back, it is not checking for falls or giving reminders.'),
        'es': ('Ziggy no puede conectar con el robot. '
               'Puede que el robot esté apagado o que su cable esté desconectado. '
               'Hasta que Ziggy diga que ha vuelto, no está atento a las caídas ni da recordatorios.'),
        'hi': ('ज़िगी रोबोट से जुड़ नहीं पा रहा है। '
               'हो सकता है रोबोट बंद हो या उसका तार निकल गया हो। '
               'जब तक ज़िगी न कहे कि वह वापस आ गया है, वह गिरने पर नज़र नहीं रख रहा और रिमाइंडर नहीं दे रहा।')},
    'still': {
        'en': ('Ziggy is still not working. It is not checking for falls or giving reminders. '
               'If this goes on, please ask the person who set Ziggy up for help.'),
        'es': ('Ziggy sigue sin funcionar. No está atento a las caídas ni da recordatorios. '
               'Si esto continúa, pide ayuda a la persona que instaló a Ziggy.'),
        'hi': ('ज़िगी अब भी काम नहीं कर रहा है। वह गिरने पर नज़र नहीं रख रहा और रिमाइंडर नहीं दे रहा। '
               'अगर ऐसा चलता रहे, तो जिसने ज़िगी को लगाया था उनसे मदद माँगिए।')},
    # This one is said by the robot itself once it is back.
    'back': {
        'en': ('I am working again. I was off for {duration}. '
               'During that time I was not checking for falls or giving reminders.'),
        'es': ('Ya estoy funcionando otra vez. Estuve apagado {duration}. '
               'Durante ese tiempo no estuve atento a las caídas ni di recordatorios.'),
        'hi': ('मैं फिर से काम कर रहा हूँ। मैं {duration} बंद रहा। '
               'उस दौरान मैं गिरने पर नज़र नहीं रख रहा था और रिमाइंडर नहीं दे रहा था।')},
}

DURATIONS = {
    'en': ('about a minute', 'about {n} minutes', 'about an hour', 'about {n} hours', 'more than a day'),
    'es': ('alrededor de un minuto', 'unos {n} minutos', 'alrededor de una hora', 'unas {n} horas', 'más de un día'),
    'hi': ('लगभग एक मिनट', 'लगभग {n} मिनट', 'लगभग एक घंटा', 'लगभग {n} घंटे', 'एक दिन से ज़्यादा'),
}


def short(locale):
    code = (locale or 'en')[:2]
    return code if code in DURATIONS else 'en'


def duration(seconds, locale):
    """A rounded length of time in words. Never more exact than the launcher can know."""
    minute, some_minutes, hour, some_hours, day = DURATIONS[short(locale)]
    minutes = round(seconds / 60)
    if minutes <= 1:
        return minute
    if minutes < 50:
        return some_minutes.format(n=minutes)
    hours = round(seconds / 3600)
    if hours <= 1:
        return hour
    if hours <= 24:
        return some_hours.format(n=hours)
    return day


def message(kind, locale, seconds=0):
    text = MESSAGES[kind][short(locale)]
    return text.format(duration=duration(seconds, locale)) if kind == 'back' else text


def saved_locale(folder):
    """The language saved for spoken reminders. Status notices use it too."""
    try:
        locale = json.loads((Path(folder)/'care-profile.json').read_text())['profile'].get('reminder_locale')
        return locale if locale in ('en_US', 'es_ES', 'hi_IN') else 'en_US'
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return 'en_US'


def installed():
    """Voice name to language tag, as this Mac lists them. Empty if the list cannot be read."""
    try:
        listing = subprocess.run(['/usr/bin/say', '-v', '?'], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    voices = {}
    for line in listing.splitlines():
        found = re.match(r'(.+?)\s+([a-z]{2,3}_[A-Za-z0-9]+)\s+#', line)
        if found:
            voices[found.group(1).strip()] = found.group(2)
    return voices


def voice_for(locale, voices):
    """A voice that can read this language, '' for the Mac's default voice, or None.

    The say program does not fail on a voice name it does not know. It quietly
    uses the default voice, which would read Hindi or Spanish words wrongly. So
    the name is checked against the installed list first.
    """
    code = short(locale)
    name, region = VOICES[code]
    if name in voices:
        return name
    if code == 'en':
        return ''  # any default voice can read English
    for exact in (True, False):
        for voice, tag in voices.items():
            if tag == region if exact else tag.startswith(code + '_'):
                return voice
    return None


def speak(text, locale='en_US'):
    """Play one notice on this Mac's own speaker. True if the voice ran to the end."""
    voice = voice_for(locale, installed())
    if voice is None:
        return False
    try:
        done = subprocess.run(['/usr/bin/say', *(['-v', voice] if voice else []), '-f', '-'],
                              input=text, text=True, timeout=60,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def wanted(login):
    """The Mac's voice is for the unattended home setup, where nobody watches a terminal."""
    choice = os.environ.get(TOGGLE)
    return choice == '1' or (bool(login) and choice != '0')


def unclean_stop(status_file):
    """When the previous launcher was last alive, if it ended without saying so. Else None.

    The launcher writes 'stopped' as its last act. A power cut or a kill leaves
    the file without it, and the newest time in the file is the last sign of life.
    """
    try:
        events = json.loads(Path(status_file).read_text())['events']
        if not events or 'stopped' in events:
            return None
        return max(float(at) for at in events.values())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def off_since(now=None, environ=None):
    """For the new session: how many seconds Ziggy was off, or None if it was not."""
    try:
        began = float((os.environ if environ is None else environ)[OFF_SINCE])
    except (KeyError, ValueError):
        return None
    seconds = (time.time() if now is None else now) - began
    return seconds if seconds >= SHORTEST else None


class StatusVoice:
    """Launcher side. Tracks one unplanned stop and says it on the Mac's speaker."""

    def __init__(self, enabled=False, folder=None, speak=speak, clock=time.monotonic, wall=time.time,
                 quiet=None, listening=lambda: False, log=lambda name: None):
        self.enabled = enabled
        self.folder = folder or (lambda: '.')
        self.speak = speak
        self.clock = clock
        self.wall = wall
        self.quiet = quiet or (lambda: quiet_hours(self.folder()))
        self.listening = listening
        self.log = log
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.kind = None      # 'fault' or 'robot' while a session is down
        self.since = None     # clock() when this stop began
        self.since_wall = None
        self.began = None     # wall time of a stop the next session should mention
        self.said = 0
        self.last = None
        self.away = False     # the robot was handed to another app on request

    def carry(self, began):
        """A stop that began before this launcher started, such as a power cut."""
        with self.lock:
            if began is not None and self.began is None:
                self.began = began

    def handed_over(self):
        """The robot was given to another app on request. Until the next greeting,
        a robot that cannot be reached is expected and is not a fault."""
        with self.lock:
            self.away = True

    def waiting(self, kind):
        """A start is being held up. It becomes a stop to mention only once it is said.

        Returns False if this wait is expected and was not recorded.
        """
        with self.lock:
            if kind == 'robot' and self.away:
                return False
            if self.kind is None:
                self.since = self.clock()
                self.since_wall = self.wall()
                self.said = 0
                self.last = None
            self.kind = kind
        self.wake.set()
        return True

    def stopped(self, kind):
        """A session ended that nobody asked to end, or could not start."""
        if not self.waiting(kind):
            return
        with self.lock:
            if self.began is None:
                self.began = self.since_wall

    def reached(self):
        """The robot answers. A wait for it that was never said is forgotten."""
        with self.lock:
            if self.kind == 'robot':
                if self.said:
                    self.kind = 'fault'
                else:
                    self.kind = self.since = self.since_wall = None

    def resumed(self):
        """A session has greeted, or ended on request. Returns how long Ziggy was off, or None."""
        with self.lock:
            began, self.began = self.began, None
            self.kind = self.since = self.since_wall = self.last = None
            self.said = 0
            self.away = False
        return None if began is None else max(0., self.wall() - began)

    def off_since(self):
        with self.lock:
            return self.began

    def due(self):
        """What the Mac should say now: 'fault', 'robot', 'still' or None."""
        with self.lock:
            kind, since, said, last = self.kind, self.since, self.said, self.last
        if not self.enabled or kind is None:
            return None
        now = self.clock()
        if said == 0:
            if now - since < (ROBOT_GRACE if kind == 'robot' else 0):
                return None
        elif now - last < (STILL_AFTER if said == 1 else min(STILL_EVERY * 2 ** (said - 2), STILL_MAX)):
            return None
        # A connected session has its microphone open and would hear the Mac.
        # During sleeping hours a notice waits. If Ziggy is still down at the
        # wake time, it is said then.
        if self.listening() or self.quiet():
            return None
        return kind if said == 0 else 'still'

    def tick(self):
        """Say what is due. Returns the kind that was attempted, or None."""
        kind = self.due()
        if not kind:
            return None
        locale = saved_locale(self.folder())
        heard = self.speak(message(kind, locale), locale)
        if not heard and short(locale) != 'en':
            # The voice for that language is missing. English is better than silence.
            heard = self.speak(message(kind, 'en_US'), 'en_US')
        with self.lock:
            if self.kind is None:
                return None  # a session came back while the words were being prepared
            # A failed attempt counts too, so a Mac without sound is not retried every few seconds.
            self.said += 1
            self.last = self.clock()
            # The person was told to wait for Ziggy to say it is back, so it must.
            if self.began is None:
                self.began = self.since_wall
        self.log('status notice spoken on this Mac' if heard else 'status notice could not be spoken on this Mac')
        return kind

    def watch(self, stop):
        """Run in a thread for the life of the launcher."""
        while not stop.is_set():
            self.wake.wait(5)
            self.wake.clear()
            if stop.is_set():
                return
            try:
                self.tick()
            except Exception:
                self.log('status notice could not be spoken on this Mac')
