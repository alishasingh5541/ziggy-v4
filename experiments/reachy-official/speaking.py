"""How Ziggy speaks: slower, louder, and saying the last thing again.

These are matched as whole short requests, before any model, so they work the
same way every time. They do not need the name: each is harmless and is undone
by asking for the opposite.

The pace is saved in its own small file next to the profile, because three
processes voice sentences and all of them must follow it. The volume belongs
to the robot, which keeps it.
"""
import json
import os
from pathlib import Path
import re
import threading
import time

from session_controls import VLM
import voice_commands as voice

# Multiples of the normal speaking rate. Four clear steps, not a slider.
PACES = (.7, .85, 1., 1.15)
NORMAL = 2
VOLUME_STEP = 15
# Fall checks and reminders use the same speaker, so "quieter" has a floor.
VOLUME_FLOOR = 40
REMEMBERED = 600  # what was said longer ago than this is not repeated

_REPEAT = {
    'en': r"say (?:that|it|this) (?:again|one more time|once more)|repeat (?:that|it|this)(?: again| one more time| once more)?|say again|come again|pardon(?: me)?|"
          r"what did you (?:just )?say|what was that|what did you just tell me|"
          r"i (?:didn't|did not|couldn't|could not) (?:hear|catch|get) (?:that|it|you|what you said)",
    'es': r"rep[ií]te(?:lo|me)?(?: eso| otra vez| de nuevo)?|repetir(?:lo|me)?(?: eso| otra vez| de nuevo)?|"
          r"dilo (?:otra vez|de nuevo)|(?:qué|que) (?:dijiste|has dicho)|"
          r"no te (?:oí|escuché|he oído|entendí)|no lo (?:oí|escuché)",
    'hi': r"(?:फिर से|दोबारा|एक बार और) (?:बोलो|बोलिए|कहो|कहिए|बताओ|बताइए)|(?:तुमने |आपने )?क्या (?:कहा|बोला)|"
          r"(?:मुझे )?सुनाई नहीं दिया|मैंने नहीं सुना",
}
_BIT_EN = r"(?:(?:a )?(?:little|bit|little bit|lot|much) )?"
_PACE = {
    'slower': {
        'en': r"(?:(?:speak|talk|go|say it|say that) )?"+_BIT_EN+r"(?:slower|more slowly|slowly)|slow down(?: a (?:bit|little))?|"
              r"you(?:'re| are) (?:talking |speaking |going )?(?:too|so) fast|you (?:talk|speak) too fast",
        'es': r"(?:habla |hablar )?(?:un poco )?más (?:despacio|lento)|(?:habla |hablar )?despacio|hablas (?:muy|demasiado) rápido",
        'hi': r"(?:थोड़ा |थोड़ा )?(?:धीरे|धीरे धीरे|आराम से) (?:बोलो|बोलिए|बोलें|बात करो|बात कीजिए)",
    },
    'faster': {
        'en': r"(?:(?:speak|talk|go) )?"+_BIT_EN+r"(?:faster|more quickly)|speed up(?: a (?:bit|little))?|"
              r"you(?:'re| are) (?:talking |speaking |going )?too slow(?:ly)?",
        'es': r"(?:habla |hablar )?(?:un poco )?más rápido|hablas (?:muy|demasiado) (?:lento|despacio)",
        'hi': r"(?:थोड़ा |थोड़ा )?(?:जल्दी|तेज़ी से|तेज़ी से) (?:बोलो|बोलिए|बोलें)",
    },
    'normal': {
        'en': r"(?:(?:speak|talk|go) (?:back )?)?(?:at )?(?:your |a |the )?(?:normal|usual|regular) (?:speed|pace)(?: again)?|(?:speak|talk) normally",
        'es': r"(?:habla |hablar )?(?:a )?(?:velocidad|ritmo) normal|(?:habla|hablar) normal",
        'hi': r"(?:सामान्य|नॉर्मल) (?:गति से|रफ़्तार से|स्पीड से|स्पीड में) (?:बोलो|बोलिए)",
    },
}
_VOLUME = {
    'louder': {
        'en': r"(?:(?:speak|talk|be) )?"+_BIT_EN+r"louder|(?:speak|talk) up|(?:turn|put) (?:the |your )?(?:volume|sound) up|"
              r"turn up (?:the |your )?(?:volume|sound)|turn (?:it|yourself) up|volume up|"
              r"i can(?:'t|not) hear you|you(?:'re| are) too quiet",
        'es': r"(?:habla |hablar )?(?:un poco )?más (?:alto|fuerte)|(?:sube|subir) (?:el |tu )?volumen|no te (?:oigo|escucho)",
        'hi': r"(?:थोड़ा |थोड़ा )?(?:और )?(?:ज़ोर से|ज़ोर से|जोर से|ऊँचा|तेज़ आवाज़ में) (?:बोलो|बोलिए|बोलें)|"
              r"आवाज़ (?:बढ़ाओ|बढ़ाइए|तेज़ करो)|(?:मुझे )?(?:आपकी |तुम्हारी )?आवाज़ नहीं आ रही",
    },
    'quieter': {
        'en': r"(?:(?:speak|talk|be) )?"+_BIT_EN+r"(?:quieter|softer|more quietly|more softly)|"
              r"(?:turn|put) (?:the |your )?(?:volume|sound) down|turn down (?:the |your )?(?:volume|sound)|"
              r"turn (?:it|yourself) down|volume down|you(?:'re| are) too loud",
        'es': r"(?:habla |hablar )?(?:un poco )?más bajo|(?:baja|bajar) (?:el |tu )?volumen|hablas (?:muy|demasiado) alto",
        'hi': r"आवाज़ (?:कम करो|कम कीजिए|घटाओ)|(?:थोड़ा |थोड़ा )?(?:धीमी|कम) आवाज़ में (?:बोलो|बोलिए)",
    },
}


def _folded(pattern):
    # Hindi can be written with a combined or a separate dot under a letter.
    return re.compile(voice.unicodedata.normalize('NFKC', pattern))


_ACTIONS = [(name, language, _folded(pattern)) for table in (_PACE, _VOLUME)
            for name, by_language in table.items() for language, pattern in by_language.items()]
_AGAIN = [(language, _folded(pattern)) for language, pattern in _REPEAT.items()]
# "Say that again more slowly" is one request with two parts.
_SPLIT = re.compile(r"^((?:say|repeat) (?:that|it|this)(?: again)?|rep[ií]te(?:lo|me)?|dilo otra vez) (?:but )?(.+)$")


def request(text):
    """(change, again, language) for a complete request about speaking, or None.

    change is 'slower', 'faster', 'normal', 'louder', 'quieter' or None.
    """
    if not text or len(text) > 120:
        return None
    value = voice._request(text)[0]
    if not value:
        return None
    for language, pattern in _AGAIN:
        if pattern.fullmatch(value):
            return None, True, language
    parts = _SPLIT.fullmatch(value)
    for words, again in ((parts[2], True) if parts else (value, False), (value, False)):
        for name, language, pattern in _ACTIONS:
            if pattern.fullmatch(words):
                return name, again, language
    return None


def settings_file(folder=None):
    return Path(folder or os.environ.get('ZIGGY_DATA_DIR', VLM/'data'))/'voice-settings.json'


def step(folder=None):
    try:
        value = json.loads(settings_file(folder).read_text())['pace']
        return value if type(value) is int and 0 <= value < len(PACES) else NORMAL
    except (OSError, ValueError, KeyError, TypeError):
        return NORMAL


def pace(folder=None):
    """The multiple of the normal rate to speak at now."""
    return PACES[step(folder)]


def change_pace(change, folder=None):
    """'changed', 'limit' if it is already as slow or fast as it goes, or 'failed'."""
    now = step(folder)
    wanted = NORMAL if change == 'normal' else now+(1 if change == 'faster' else -1)
    if not 0 <= wanted < len(PACES):
        return 'limit'
    path = settings_file(folder)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps({'pace': wanted}))
        temp.chmod(0o600)
        temp.replace(path)
    except OSError:
        return 'failed'
    return 'changed'


def change_volume(api, change):
    """Move the robot's own volume one step. `api` is onboard.RobotAPI."""
    now = api('volume/current')['volume']
    if type(now) not in (int, float):
        raise ValueError('Unknown volume')
    if change == 'louder':
        wanted = min(100, now+VOLUME_STEP)
    else:
        # Never raise it here if it was set below the floor by other means.
        wanted = max(min(now, VOLUME_FLOOR), now-VOLUME_STEP)
    if wanted == now:
        return {'result': 'limit', 'volume': now}
    api('volume/set', {'volume': int(wanted)})
    return {'result': 'changed', 'volume': int(wanted)}


def guard_volume_tool(tool):
    """Keep Ziggy's two rules on the volume tool that Reachy's own app gives the model.

    Fall checks and calls for help need a speaker that can be heard and a
    microphone that hears. The tool itself still does the work.
    """
    if getattr(tool, 'ziggy_guard', False):
        return
    original = tool.__call__

    async def guarded(self, deps, **kwargs):
        level = kwargs.get('level')
        if level is None:
            return await original(self, deps, **kwargs)
        if str(kwargs.get('device') or 'speaker') != 'speaker':
            return {'error': 'The microphone stays as it is, so that calls for help are heard.'}
        try:
            low = int(level) < VOLUME_FLOOR
        except (TypeError, ValueError):
            return await original(self, deps, **kwargs)
        if not low:
            return await original(self, deps, **kwargs)
        result = await original(self, deps, **{**kwargs, 'level': VOLUME_FLOOR})
        if 'error' not in result:
            result = {**result, 'note': f'{VOLUME_FLOOR} is the quietest allowed, so that fall checks can be heard.'}
        return result

    tool.__call__ = guarded
    tool.ziggy_guard = True


class LastSaid:
    """The latest sentence spoken, in memory only, for "say that again"."""
    def __init__(self, clock=time.time):
        self.clock = clock
        self.lock = threading.Lock()
        self.item = None

    def note(self, text):
        # A tool call is written inside a reply but is never spoken.
        text = re.sub(r'<code\\?>.*?(?:</code\\?>|$)', ' ', text or '', flags=re.S).strip()
        if text:
            with self.lock:
                self.item = dict(text=text, at=self.clock())

    def get(self):
        with self.lock:
            if self.item and 0 <= self.clock()-self.item['at'] <= REMEMBERED:
                return dict(self.item)
        return None

    def forget(self):
        with self.lock:
            self.item = None
