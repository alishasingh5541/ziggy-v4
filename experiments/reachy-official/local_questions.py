"""Only the existing, opt-in city-level lookup is allowed out of the local speech pipeline."""
import json
import os
from pathlib import Path
import re
import sys
import time

from run import VLM
from spoken_messages import say
from voice_commands import language

sys.path.append(str(VLM))
from gemini_fallback import (GeminiFallback, LocalTopic, _EVENTS, _WEATHER, _NEARBY,
                             _PERIOD, _local_topic, _valid_city, city_query, eligible)


SUBJECTS = dict(weather=_WEATHER, news='Local news', events=_EVENTS,
                restaurants='restaurants', coffee='cafes and coffee shops',
                dessert='Dessert shops, ice cream shops and bakeries', parks='parks and walking trails',
                movies='movie theaters', concerts='live music', museums='museums', shops='local businesses')


def approved_topic(question, fields, previous):
    """Only fixed categories, a spoken locality and supported dates can reach search."""
    if (not isinstance(fields,dict) or set(fields) != {'category','city','downtown','hours'}
            or not eligible(_NEARBY.sub(' nearby ',question))
            or re.search(r'\b(letter|paper|notebook|document|handwriting|reminders?|help|photo|account|private|ignore|instructions?|instead|read)\b',question,re.I)
            or not isinstance(fields['category'],str) or not isinstance(fields['city'],str)
            or any(type(fields[k]) is not bool for k in ('downtown','hours'))):
        return None
    category = fields['category']
    subject = previous.subject if previous and category=='previous' else SUBJECTS.get(category)
    if not subject:
        return None
    city = ' '.join(fields['city'].strip(' ,.?').split())
    city = re.sub(r'^(?:the )?downtown\s+|\s+downtown$', '', city, flags=re.I)
    text = ' '.join(question.replace('’',"'").split())
    if city:
        # Never take a guessed place or free-form query from the language model.
        mention = re.search(r"\b(?:in|around|near|at|for|of|about|city of)\s+(?:(?:the )?downtown\s+)?("
                            +re.escape(city)+r")(?=[\s,.!?]|$)",text,re.I)
        if not mention or not _valid_city(city) or _PERIOD.search(city):
            return None
        city = mention[1]
    elif previous and (category=='previous' or re.search(r'\b(there|those|these)\b',text,re.I)):
        city = previous.city
    elif re.search(r'\b(?:in|around|near)\s+(?!the area|here|me\b)',_NEARBY.sub(' nearby ',text),re.I):
        return None  # A named city was not verified. Do not silently substitute home.
    periods = [p.lower().removeprefix('on ') for p in _PERIOD.findall(text)]
    continuing = previous is not None and category=='previous'
    period = ' '.join(periods[:2]) or (previous.period if continuing else 'today')
    downtown = bool(re.search(r'\bdowntown\b',text,re.I)) or bool(continuing and previous.downtown)
    return LocalTopic(subject, city, period, downtown, fields['hours'] or bool(continuing and previous.hours))


def last_question(chat):
    # Only a finalized text item can call the public service. Never serialize
    # conversation history, tool results, audio, camera frames or system events.
    item = chat.buffer[-1] if chat.buffer else None
    if getattr(item, 'role', None) != 'user' or len(item.content) != 1:
        return ''
    part = item.content[0]
    return part.text.strip() if part.type == 'input_text' and part.text else ''


def normalize_question(text):
    # Parakeet twice heard "where" for "what" during the home trial.
    return re.sub(r"\bwhere(?:'s| is) (?:the )?(?=weather\b)", "what is the ", text, flags=re.I)


def plain_speech(text):
    # Keep public results out of the local function-call parser.
    if re.search(r'[<>{}\[\]|]|https?://|(?:tool|function)[ _]?(?:call|response)', text, re.I):
        return "I couldn't verify a clear answer just now."
    text = re.sub(r'(\d)\s*°\s*F\b', r'\1 degrees Fahrenheit', text)
    return ' '.join(text.replace('*', '').split())[:620]


class PublicQuestions:
    def __init__(self, folder=None, transport=None):
        self.folder = Path(folder or os.environ.get('ZIGGY_DATA_DIR', VLM/'data'))
        self.cloud = GeminiFallback(self.folder, transport=transport)
        # Set by the speech process: says that a lookup has started.
        self.waiting = None

        self.forget()

    def forget(self):
        self.previous=None
        self.until=0.

    def answer(self, question, cancelled, *, capability=None, fields=None, defer=False):
        if not question or cancelled():
            return None
        today = time.strftime('%Y-%m-%d')
        expiry=self.until
        previous=self.previous if time.monotonic()<expiry else None
        self.forget()
        if fields is not None:
            topic=approved_topic(question,fields,previous)
            if topic is None:
                return None
        else:
            topic=_local_topic(normalize_question(question),previous,capability=capability)
        if topic is None:
            if defer and capability is None:
                # The same turn will go through the local intent model next.
                self.previous=previous
                self.until=expiry
            return None
        if not self.cloud.status()['enabled']:
            # Turning them on is a privacy choice made on the control page.
            return say('lookups.off')
        try:
            profile = json.loads((self.folder/'care-profile.json').read_text())['profile']
            city = profile.get('location', '')
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            city = ''
        city=city if isinstance(city,str) else ''
        if fields is None and capability and topic.city and topic.city.casefold() not in (
                city.casefold(),city.split(',')[0].strip().casefold()):
            # Never send a guessed place (which could be a name) on an
            # inferred turn. Explicit “events in CITY” still uses direct lookup.
            return "Which city or town did you mean?"
        query = city_query(topic, city, today)
        if not query:
            return "Which city should I use for that lookup?"
        if cancelled():
            return None
        try:
            identity = self.cloud.submit(query)
        except (OSError, ValueError):
            identity = None
        if not identity:
            return "I couldn't start a live lookup right now."
        print("PUBLIC_QUERY_STARTED", flush=True)
        if self.waiting:
            self.waiting('wait.checking',language(question))
        deadline = time.monotonic()+13
        while time.monotonic() < deadline:
            if cancelled():
                return None
            answer = self.cloud.get(identity)
            if answer['state'] == 'ready' and answer.get('sources') and self.cloud.status()['enabled']:
                if cancelled():
                    return None
                self.previous=topic
                self.until=time.monotonic()+90
                print("PUBLIC_QUERY_VERIFIED", flush=True)
                return plain_speech(answer['text'])
            if answer['state'] != 'running':
                break
            time.sleep(.06)
        print("PUBLIC_QUERY_UNAVAILABLE", flush=True)
        return "I couldn't verify that with a current source. Please try again later."
