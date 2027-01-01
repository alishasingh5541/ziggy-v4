"""Local use cases shared by both sides of the official conversation service.

Page and object requests and results cross a private local socket. Neither a picture nor the resident's profile goes to a public service.
"""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from run import VLM

sys.path.append(str(VLM))
from companion import REASSURANCE, document_request, phrase_key
from safety import explicit_reply
import voice_commands as voice
from reminder_changes import ReminderDialog, clock, timing
from reminder_schedule import next_occurrence
from page_reader import ADDRESSEE, PageMemory, Reading, requested_language, response_locale
from room_search import search_room
from medication import SCHEDULE, guard as medication_guard
from spoken_messages import say
import speaking
import private_reminders


def spoken_text(text):
    # A page or a reminder is untrusted content. Never pass it to the tool
    # parser as markup, or to macOS as an embedded speech command.
    text = re.sub(r'<[^>]*>|\[\[.*?\]\]', ' ', text, flags=re.S)
    return ' '.join(re.sub(r'[<>\[\]{}|]', ' ', text).split())


def camera_paused(locale):
    """The camera is off while Ziggy is awake. Say the spoken way to turn it on."""
    return say('camera.off_cannot_do',locale)+' '+voice.video_hint(locale[:2])


def reminders(question, folder):
    q = question.lower().replace('’', "'").strip(' .!?¿¡')
    if blocked := medication_guard(q):
        return blocked
    if not SCHEDULE.search(q):
        return None
    hindi = bool(voice.HI.search(q))
    spanish = bool(re.search(r'\b(recordatorios?|medicamentos?|medicinas?|pastillas?)\b', q))
    if re.search(r"\b(don't|do not|don't need|no leas|no me digas)\b",q):
        return 'De acuerdo.' if spanish else 'Okay.'
    if (re.search(r"\b(set|create|change|delete|cancel|update|add|remove|edit|new|agrega|cambia|borra|elimina|crea)\b",q)
            and not re.search(r"\b(already set|have.*set|what.*set|which.*set|time.*set|when.*set)\b",q)):
        return ('¿Qué te recuerdo y cuándo? No cambié nada.' if spanish else
                'क्या याद दिलाना है और कब? अभी कुछ नहीं बदला है।' if hindi else
                'What should I remind you about, and when? Your schedule is unchanged.')
    if not hindi and not re.search(r"\b(when|what|which|how many|tell|read|check|list|show|any|upcoming|today|next|time|daily|my|do i|do you|reminders?|cuándo|cu[aá]les|qu[eé]|recordatorios?|hora|tengo)\b", q):
        return None
    try:
        p = json.loads((folder/'care-profile.json').read_text())['profile']
        now = datetime.now(ZoneInfo(p.get('time_zone','America/Los_Angeles')))
        start=now.replace(second=0,microsecond=0)
        if re.search(r'\btomorrow\b|कल',q):
            start=(start+timedelta(days=1)).replace(hour=0,minute=0)
        day_only=bool(re.search(r'\b(?:today|tomorrow|hoy)\b|आज|कल',q))
        daily_only=bool(re.search(r'\b(?:daily|diarios)\b|रोज़',q))
        next_only=bool(re.search(r'\b(next|próximo|siguiente)\b|अगला|अगले',q))
        if day_only and not next_only:
            start=start.replace(hour=0,minute=0)
        entries=[]
        for row in p['reminders']:
            if daily_only and row.get('repeat','daily')!='daily':continue
            when=next_occurrence(row,start)
            if when and (not day_only or when.date()==start.date()):
                entries.append((when,row))
        entries.sort(key=lambda entry:entry[0])
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        if hindi:return 'मैं आपके रिमाइंडर नहीं खोल सका।'
        return 'No puedo abrir tus recordatorios.' if spanish else "I couldn't open the saved reminders."
    if not entries:
        if hindi:return 'इस समय कोई रिमाइंडर नहीं है।'
        return 'No tienes recordatorios pendientes.' if spanish else 'There are no upcoming reminders for that schedule.'
    lang='hi' if hindi else 'es' if spanish else 'en'
    if next_only:
        when,row=entries[0]
        intro={'hi':'अगला रिमाइंडर','es':'Tu próximo recordatorio','en':'Your next reminder'}[lang]
        return f"{intro}, {spoken_text(row['label'])}, {when:%B %d}, {clock(when.strftime('%H:%M'))}."
    if all(not row.get('repeat') and not row.get('on') for _,row in entries):
        intro='आपके रोज़ के रिमाइंडर।' if hindi else 'Tus recordatorios diarios.' if spanish else 'Your daily reminders.'
        return intro+' '+' '.join(f"{clock(row['at'])}, {spoken_text(row['label'])}."
                                   for _,row in sorted(entries,key=lambda item:item[1]['at']))
    intro='आपके रिमाइंडर।' if hindi else 'Tus recordatorios.' if spanish else 'Your reminders.'
    return intro + ' ' + ' '.join(f"{spoken_text(row['label'])}, {timing(row,lang)}." for _,row in entries)


def hold_request(q):
    return bool(re.search(r"\b(?:(?:keep|hold) (?:your )?(?:head|antennas?|camera)(?: and (?:your )?(?:head|antennas?))? (?:still|steady)|stop (?:moving|shaking) (?:your )?(?:head|antennas?|camera))\b",q,re.I))


def document_kind(question, recent=False):
    q = ' '.join(question.lower().replace('’',"'").split())
    if re.search(r'\b(reminders?|medications?|recordatorios?)\b', q):
        return None
    if (re.search(r'(?:पत्र|चिट्ठी|कागज|कागज़|दस्तावेज|पन्ना|लेटर|नोटिस)',q)
            and re.search(r'पढ़|पढ़|बताइ|बताओ|सुनाओ|समझाओ|लिखा|सारांश',q)):
        return response_locale(question),False
    if requested_language(q) and re.search(
            r'\b(?:read|translate|summari[sz]e) (?:me )?(?:this|that|it)(?: (?:to|for) me)? '
            r'(?:(?:letter|document|page|paper|note|notice) )?(?:in|into|to) \w+',q):
        return response_locale(question),False
    if re.search(r"\b(?:summarize|summarise|explain|interpret)\b.{0,40}\b(?:letter|document|note|paper|notice|page)\b",q):
        return response_locale(question),False
    if re.search(r"\b(?:what does (?:it|this|that) say|read (?:it|this|that)(?: (?:again|now|for me|to me))?)[?.! ]*$", q):
        return response_locale(question),False
    if not (document_request(q, 'read this letter' if recent else '') or
            re.search(r"\b(?:read|try reading|what (?:does|is)|what's written|tell me what|can you see|do you see)\b.{0,68}\b(?:letter|notebook|paper|page|handwriting|document|notice|envelope|postcard)\b",q)
            or re.search(r'\b(?:read|tell me what).{0,32}\b(?:holding up|showing you|in my hand)\b',q)
            or (recent and re.fullmatch(r"(?:please )?(?:try again|read it again|try it again|how about now|can you read it now)[?.! ]*",q))):
        return None
    locale = response_locale(question)
    return locale, bool(re.search(r'hand.?writ|cursive|notebook|cuaderno|mano',q))


class HomeActions:
    def __init__(self, folder=None, connection=None, photo_reader=None, resolve_item=None, room_reader=None):
        self.photo_reader=photo_reader
        self.resolve_item=resolve_item
        self.room_reader=room_reader
        self.page=PageMemory()
        self.folder = Path(folder or os.environ.get('ZIGGY_DATA_DIR', VLM/'data'))
        self.recent_until = 0
        self.last_handwriting = False
        self.connection = connection
        self.buffer = b''
        self.checking = self.explained = None
        self.last = speaking.LastSaid()
        self.about_speaking = False
        if connection is None and 'ZIGGY_READER_FD' in os.environ:
            self.connection = socket.socket(fileno=os.dup(int(os.environ['ZIGGY_READER_FD'])))

        self.dialog = ReminderDialog(self.control)

    def control(self, action, body, cancelled):
        """Speak only after the existing client/observer has acknowledged the command."""
        if not self.connection or cancelled():
            return None
        key=secrets.token_hex(12)
        end=time.monotonic()+3.3
        try:
            self.connection.sendall((json.dumps(dict(key=key,task='voice_control',action=action,
                body=body,expires=end))+'\n').encode())
            while self.connection and not cancelled() and time.monotonic()<end:
                for result in self.receive(.06):
                    if result.get('key')==key:
                        return result.get('result')
        except (OSError,ValueError):
            return None
        return None

    def remember(self, tokens):
        """Pass a reply through and keep its words for "say that again"."""
        said=[]
        try:
            for token in tokens:
                said.append(getattr(token,'text',token))
                yield token
        finally:
            # "Okay, I'll speak more slowly" is not what anyone wants repeated.
            if not self.about_speaking:
                self.last.note(''.join(said))

    def private_reminder(self, question, cancelled):
        """The detail of a private reminder that was just announced, or None."""
        wanted=private_reminders.asked(question)
        if not wanted:
            return None
        language,vague,named=wanted
        pending=self.dialog.pending
        if vague and (voice.state() or pending and time.monotonic()<self.dialog.expires):
            return None
        found=(self.control('voice_reminder_detail',{'recent':vague},cancelled) or {}).get('reminders')
        if cancelled():
            return ''
        if not found:
            return say('private.none',language) if voice.state() else None
        self.dialog.reset()
        return ' '.join(say('private.detail',language,time=item['time'],label=spoken_text(item['label']))
                        for item in found)

    def camera_on(self, locale, cancelled):
        self.dialog.reset()
        result=self.control('voice_video',{'enabled':True},cancelled)
        return '' if cancelled() else voice.video_reply(result,locale)

    def device_status(self, locale, cancelled):
        state=self.control('voice_status',{},cancelled)
        return '' if cancelled() else voice.status_reply(state,locale)

    def device(self, action, question, cancelled):
        """Carry out what the model understood. The rules are the same as for the
        plain phrases: the camera needs the name, and every reply is a fixed one
        that reports what really happened.
        """
        if cancelled() or not action or self.checking or voice.state():
            return None
        locale=voice.language(question)
        if action=='camera_on':
            return (self.camera_on(locale,cancelled) if voice.named_request(question)
                    else voice.video_hint(locale))
        if action=='status':
            return self.device_status(locale,cancelled)
        if action=='abilities':
            return voice.abilities_reply(locale)
        if action=='repeat':
            return self.speak_differently(None,True,locale,cancelled)
        return self.speak_differently(action,False,locale,cancelled)

    def speak_differently(self, change, again, language, cancelled):
        """Slower, louder and "say that again". Always a fixed local answer."""
        self.about_speaking=True
        reply=''
        if change:
            if change in ('louder','quieter'):
                outcome=(self.control('voice_volume',{'change':change},cancelled) or {}).get('result','failed')
            else:
                outcome=speaking.change_pace(change,self.folder)
            if cancelled():
                return ''
            limit={'slower':'slowest','faster':'fastest','louder':'loudest','quieter':'quietest'}.get(change)
            reply=say('speak.'+change if outcome=='changed' else
                      'speak.'+limit if outcome=='limit' else 'speak.unchanged',language)
            if outcome=='changed' and again:
                reply=''  # hearing it again is the answer
        if self.checking:
            # Someone hard of hearing has to be able to hear the question itself.
            return (reply+' '+say('repeat.check',language)).strip()
        pending=self.dialog.pending
        if pending and pending.get('change') and time.monotonic()<self.dialog.expires:
            return (reply+' '+spoken_text(pending['prompt'])).strip()
        if not again:
            return reply
        notice=self.control('voice_last',{},cancelled) or {}
        latest=max((item for item in (self.last.get(),notice) if item and item.get('text')),
                   key=lambda item:item['at'],default=None)
        if cancelled():
            return ''
        said=spoken_text(latest['text']) if latest else say('repeat.nothing',language)
        return (reply+' '+said).strip()

    def waiting(self, name, locale, after=.3):
        """Ask the client to say that an answer is on its way. Never waits for it."""
        if self.connection:
            try:
                self.connection.sendall((json.dumps(dict(task='waiting',name=name,locale=locale,after=after))+'\n').encode())
            except OSError:
                pass

    def receive(self, timeout=0.):
        """Drain framed state changes without blocking the speech worker."""
        while self.connection:
            if b'\n' not in self.buffer:
                if not select.select([self.connection],[],[],timeout)[0]:
                    return
                part=self.connection.recv(131072)
                if not part or len(self.buffer)+len(part)>8_100_000:
                    self.connection.close()
                    self.connection=None
                    self.checking=None
                    self.buffer=b''
                    return
                self.buffer+=part
                continue
            line,self.buffer=self.buffer.split(b'\n',1)
            result=json.loads(line)
            if 'turn_priority' in result:
                self.checking=result['turn_priority']
                if self.checking:
                    self.dialog.reset()
            else:
                yield result
            timeout=0.

    def followup(self, question, cancelled, *, summarize=False):
        page = self.page.current()
        if cancelled():
            return None
        if not page or not self.photo_reader:
            return "I no longer have that page. Please show it to me again."
        photo, locale = page
        print('LOCAL_PAGE_FOLLOWUP',flush=True)
        # Reuse the exact photo without extending its expiry. A change of
        # language alone is a summary request, not permission to reveal names.
        locale=response_locale(question,locale)
        # Often quick, so only speak up if it is not.
        self.waiting('wait.looking',locale,after=2)
        return self.photo_reader(photo,locale,cancelled,followup=None if summarize else question)

    def _stream_page(self, parts, photo, locale, cancelled):
        """Commit a follow-up photo only when the spoken turn has received a reading."""
        read=False
        for part in parts:
            if cancelled():
                return
            read=read or isinstance(part,Reading)
            yield part
        if read and not cancelled():
            self.page.remember(photo,locale)

    def answer(self, question, cancelled, *, room=None, room_locale='en_US', edit_reminder=False, read_document=False,
               spoken_request=None):
        if not question or cancelled():
            return None
        # The independent incident controller decides if this is timely and
        # clears the check-in. The chat model should never invent another one.
        # Discard late camera results belonging to cancelled requests.
        try:
            for _ in self.receive():
                pass
        except (OSError,ValueError):
            self.checking=None
        key = phrase_key(question)
        self.about_speaking=False
        manner=None if spoken_request or voice.state() else speaking.request(question)
        # With an alert open, "say that again" is answered by the alert's own state below.
        # An unclear yes or no to a reminder has its own way of asking again.
        if manner and (manner[0] or voice.incident_status()!='alert') and not (
                manner[1] and not manner[0] and not self.checking and self.dialog.pending
                and self.dialog.pending.get('change')):
            return self.speak_differently(*manner,cancelled)
        command=voice.standby_command(question)
        if spoken_request and spoken_request[0]=='help':
            self.dialog.reset()
            self.recent_until=0
            result=self.control('voice_distress',{'heard':spoken_request[1]},cancelled)
            if cancelled():
                return ''
            outcome=(result or {}).get('status')
            if outcome=='raised':
                return ''  # exactly one announcement, from the safety controller
            if outcome=='active':
                return voice.alert_reply(question)
            return voice.alert_reply(question,failed=True)
        if spoken_request and spoken_request[0]=='okay':
            self.dialog.reset()
            self.recent_until=0
            result=self.control('voice_okay',{'heard':spoken_request[1],'incident':spoken_request[2]},cancelled)
            if cancelled():
                return ''
            if (result or {}).get('cleared'):
                self.checking=None
                return say('glad',voice.language(question))
            # Not accepted. The open question or alert goes on, below.
        if voice.incident_status()=='alert' and not voice.reassurance(question):
            # A follow-up can be hard to transcribe. Always report the actual
            # state of an open simulation before returning to ordinary chat.
            self.dialog.reset()
            return voice.alert_reply(question)
        if spoken_request and spoken_request[0]=='clarify':
            return voice.clarify_help(question)
        if not command and not self.checking and voice.unnamed_sleep(question):
            # Nothing is paused. Say how to ask, so the model cannot claim it was.
            return voice.sleep_hint(voice.language(question))
        if command and not self.checking:
            self.dialog.reset()
            self.page.clear()
            self.last.forget()
            self.recent_until=0
            result=self.control('voice_mode',{'quiet':command=='sleep'},cancelled)
            if isinstance(result,dict) and result.get('motion_unavailable'):
                stuck=say('head.stuck',voice.language(question))
                # Awake with the camera off: say the spoken way to turn it on.
                return stuck+' '+voice.video_hint(voice.language(question)) if command=='wake' else stuck
            if result:
                return voice.voice_reply(command,voice.language(question))
            # Nothing changed. Say what is still true and what to do by voice.
            return voice.standby_failed(command,voice.language(question))
        if voice.reassurance(question) or explicit_reply(question)=='okay':
            self.dialog.reset()
            self.recent_until=0
            if voice.HI.search(question):
                return say('glad','hi')
            return say('glad','es' if key in REASSURANCE else 'en')
        if voice.direct_help(question) or (self.checking and explicit_reply(question)=='help'):
            self.dialog.reset()
            self.recent_until=0
            # For an existing check keep V1's acknowledgement. For a new
            # alert the controller alone announces what it has actually done.
            if self.connection and not self.checking:
                return ''
            if voice.HI.search(question):
                return say('help.cannot_call','hi')
            return say('help.cannot_call','es' if re.search(r'ayuda|levantarme|estoy bien|ayúdame',key) else 'en')
        if self.checking:
            # The observer alone decides whether the user answered. Keep
            # unrelated turns out of chat/tools until its decision arrives.
            if self.explained==self.checking:
                return ''
            self.explained=self.checking
            return "I heard you. Let's finish the safety check first."
        private=self.private_reminder(question,cancelled)
        if private is not None:
            return private
        if voice.state():
            return ''
        locale=voice.language(question)
        if voice.video_on_command(question):
            return self.camera_on(locale,cancelled)
        if voice.unnamed_video_on(question):
            # Nothing was turned on. Say how to ask.
            return voice.video_hint(locale)
        if voice.status_question(question):
            return self.device_status(locale,cancelled)
        if voice.abilities_question(question):
            return voice.abilities_reply(locale)
        if blocked := medication_guard(question):
            self.dialog.reset()
            return blocked
        if not room and (self.dialog.extract or self.dialog.pending):
            change=self.dialog.answer(question,cancelled,explicit=edit_reminder)
            if change is not None:
                # Dashboard labels can contain markup. They are speech, never tools.
                return spoken_text(change)
        # Gemma selects the physical search and grounds the item in the
        # current request. The robot only receives an opaque capture request.
        sweep=room=='overview'
        subject='room' if sweep else None
        if room=='find':
            subject=self.resolve_item(question,cancelled) if self.resolve_item else None
            if cancelled():
                return None
            if not subject:
                return ('¿Qué objeto quieres que busque?' if room_locale.startswith('es') else
                        'Which object should I look for?')
        hold=hold_request(question)
        q=question.casefold().replace('’',"'")
        if re.fullmatch(r"(?:please )?(?:forget|clear|discard) (?:the |my |that |this |last )*(?:letter|document|page|notice)[.!? ]*",q):
            self.page.clear()
            self.last.forget()  # it may hold what the page said
            if self.connection:
                try:
                    self.connection.sendall(b'{"task":"forget"}\n')
                except OSError:
                    pass
            self.recent_until=0
            return "I've cleared the saved page."
        kind=document_kind(question, time.monotonic()<self.recent_until)
        if read_document and not kind:
            kind=response_locale(question),False
        # Explicit new captures replace the old page even if the new one fails.
        # Reference to a letter must never trigger a public search or a fresh
        # camera capture just because the routing model picked the print tool.
        new_page=re.search(r"\b(?:new|next|another|different|second|other|nueva|otra|siguiente)\s+(?:letter|document|page|note|notice|paper|carta|página)\b",q)
        capture = new_page or re.search(
            r"\b(?:try again|read it again|retake|scan again|take (?:another|a new) (?:picture|photo)|"
            r"(?:read|scan|look at) (?:me )?(?:this|the|the new|my) (?:letter|note|page|document|paper|notice)|"
            r"what does (?:this|it) say|(?:lee|léeme) esta (?:carta|página))\b",q)
        # A challenge or explicit re-read needs new evidence even if a page
        # is still in memory. Ordinary content questions use the same photo.
        retake = re.search(
            r"\b(?:re[- ]?read|retake|rescan)\b|\b(?:read|scan|photograph|capture|look at|try reading)"
            r"\b.{0,52}\b(?:again|once more|one more time|afresh)\b|"
            r"\b(?:lee|leer|léeme)\b.{0,45}\b(?:de nuevo|otra vez)\b",q)
        if retake and (kind or self.page.current() or re.search(r'\b(?:document|letter|page|carta|página)\b',q)):
            capture=True
            kind=kind or (response_locale(question),False)
        if new_page and not kind and re.search(r"\b(?:see|read|look|show|explain|scan|summari[sz]e|lee|léeme|mira)\b",q):
            kind=response_locale(question),False
        if not subject and not hold:
            if (not retake and not new_page and self.page.current() and requested_language(question)
                    and re.search(r"\b(?:read|translate|summari[sz]e|explain) (?:me )?(?:it|that|the same (?:letter|page))\b|"
                                  r"(?:इसे|उसे|इसका|उसका|इसी पत्र)",q)
                    and not ADDRESSEE.search(q)):
                return self.followup(question,cancelled,summarize=True)
            reference=re.search(r"\b(?:letter|document|notice|paper|page|carta|documento|página)\b",q)
            prior=re.search(r"\b(?:you (?:just|already) read|previous (?:letter|page)|just showed you|read earlier)\b",q)
            # Keep addressee questions local even when they omit the word "letter".
            addressee=ADDRESSEE.search(q)
            if (reference or addressee) and not retake and (prior or (not capture and self.page.current())):
                return self.followup(question,cancelled)
        if not kind and not subject and not hold:
            self.recent_until = 0
            return reminders(question,self.folder)
        task='document' if kind else 'find' if subject else 'hold'
        if task=='document':
            self.page.clear()
        locale, handwritten = kind or (room_locale,False)
        if task!='find' and time.monotonic()<self.recent_until and (not document_kind(question)
                or re.search(r'\bread (?:it|that)(?: (?:again|now|to me|for me))?[?.! ]*$',question,re.I)):
            handwritten = self.last_handwriting
        self.last_handwriting = handwritten
        self.recent_until = 0 if subject else time.monotonic()+90
        # Spoken to someone who may not be able to see or reach a screen.
        unavailable=say('camera.cannot_look' if subject else 'camera.cannot_read',locale)+' '+say('try_again',locale)
        if task=='hold':
            unavailable=say('head.not_still',locale)
        if self.connection is None:
            return unavailable
        key = secrets.token_hex(12)
        deadline = time.monotonic()+({'find':36,'document':29}.get(task,19))
        try:
            command = dict(key=key,task=task,handwriting=handwritten,locale=locale,expires=deadline)
            if voice.HI.search(question):
                # The room search answers in English or Spanish. The cue need not.
                command['spoken']='hi_IN'
            self.connection.sendall((json.dumps(command)+'\n').encode())
            while time.monotonic()<deadline:
                if cancelled():
                    return None
                if not self.connection:
                    break
                for result in self.receive(.08):
                    if result.get('key')!=key:
                        continue
                    if task=='find' and result.get('views'):
                        if cancelled() or self.checking:
                            return ''
                        if not self.room_reader:
                            return unavailable
                        return self.room_reader(result['views'],subject,locale,cancelled,sweep=sweep)
                    if result.get('photo') and task=='document':
                        if cancelled():
                            return None
                        if not self.photo_reader or not -1<=time.time()-result.get('captured_at',0)<=5:
                            return unavailable
                        photo=result['photo']
                        answer=self.photo_reader(photo,locale,cancelled)
                        if answer is not None and not isinstance(answer,str):
                            return self._stream_page(answer,photo,locale,cancelled)
                        if isinstance(answer,Reading) and not cancelled():
                            self.page.remember(photo,locale)
                        return answer
                    return spoken_text(result.get('text','')) or unavailable
        except (OSError, ValueError):
            pass
        return unavailable


def page_images(dashboard, stopping, cancelled):
    """Briefly tap the live decoder. Older SDKs fall back to a fresh preview."""
    import base64
    import subprocess
    if dashboard.document_burst is not None:
        try:
            return dashboard.document_burst(cancelled)
        except (ValueError,AttributeError,TypeError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
            print('PAGE_CAMERA_FALLBACK',type(exc).__name__,flush=True)
            if cancelled():
                return None
    since = time.monotonic()+.24
    while time.monotonic()<since+2.1 and not stopping.wait(.035):
        if cancelled():
            return None
        current=dashboard.frame
        if current and current[0]>=since:
            return dict(frame='data:image/jpeg;base64,'+base64.b64encode(current[1]).decode(),
                        captured_at=time.time()-(time.monotonic()-current[0]))
    return None


def wait_until_spoken(handler, stopping, cancelled, link, *, startup=7, maximum=150, response_audio=None):
    """The model finishes before audio drains. Wait for the actual playback clock."""
    start=time.monotonic()
    last_sound=None
    while time.monotonic()-start<maximum and not stopping.wait(.025):
        if cancelled() or select.select([link],[],[],0)[0]:
            return 'INTERRUPTED'
        now=time.monotonic()
        if response_audio is not None and not response_audio.is_set():
            if now-start>=startup:
                return 'MISSING'
            continue
        if handler.playback_pending_frames or handler.playback_until>now:
            last_sound=now
        elif last_sound is None:
            if now-start>=startup:
                return 'MISSING'
        elif handler._response_done_event.is_set() and now-last_sound>.2:
            return 'COMPLETE'
    return 'INTERRUPTED'


def read_letter(request,dashboard,robot,stopping,cancelled):
    """Wait for a page, then hand ONE still to the local multimodal worker."""
    started=time.monotonic()
    print('PAGE_REQUEST',flush=True)
    dashboard.clear_photo()
    dashboard.reader_stage='looking'
    cue=getattr(dashboard,'page_cue',None)
    adjusted=False
    # These are checks for a page, never separate transcriptions. Safety
    # automatically resumes after eight seconds even if the page arrives late.
    for offset in (0.,1.2,2.6,4.,5.5,7.,8.5,10.,11.5):
        while time.monotonic()<started+offset:
            if cancelled() or stopping.wait(.04):
                return '',False
        if cancelled() or request['expires']-time.monotonic()<2 or time.monotonic()-started>12.5:
            break
        if not adjusted and time.monotonic()-started>=4:
            dashboard.reader_stage='adjust'
            if cue:
                cue(request['locale'],cancelled)
            adjusted=True
        if not robot.wait_for_stillness(cancelled):
            continue
        frames=page_images(dashboard,stopping,cancelled)
        if not frames or cancelled():
            continue
        if 'source_size' in frames and not robot.wait_for_stillness(cancelled):
            continue
        body=dict(frame=frames['frame'],captured_at=frames.get('captured_at',time.time()),
                  focused='source_size' in frames,handwriting=request['handwriting'],locale=request['locale'],
                  task='document',identity=request['key'])
        answer=dashboard.request('read_page',body,timeout=3,cancelled=cancelled)
        if cancelled():
            return '',False
        if not answer.get('ok'):
            break
        result=answer['data']
        if result.get('issue')=='photo':
            if 'source_size' in frames:
                dashboard.show_photo(result['photo'],frames)
                print('PAGE_BURST_SELECTED',frames['source_size'],frames['page_size'],frames['burst'],flush=True)
            dashboard.reader_stage='captured'
            return result,False
        if result.get('issue')!='no_text':
            break
    if cancelled():
        return '',False
    dashboard.reader_stage='retry'
    print('PAGE_NO_PHOTO',flush=True)
    return say('page.unclear',request['locale']),True


def read_requests(link, dashboard, manager, robot, stopping, active, handler=None, publish=None):
    """Exclusive motion ownership for a local camera request, with safety priority."""
    import queue
    def release():
        try:
            manager.clear_move_queue()
            robot.release_page_pose(closing=stopping.is_set(),stopping=stopping.is_set)
        finally:
            dashboard.reading=dashboard.searching=False
            dashboard.reader_stage=None

    # The next attempt can arrive during the adjustment window. Transfer the
    # existing hold directly, without a single frame of tracking between reads.
    with link,link.makefile('rb') as incoming, ExitStack() as pose:
        pinned=False
        for line in incoming:
            request=json.loads(line)
            if request.get('task')=='voice_control':
                result=None
                if (not stopping.is_set() and time.monotonic()<request['expires'] and
                        not dashboard.changing.locked()):
                    try:
                        result=dashboard.voice_control(request['action'],request['body'],active())
                    except (queue.Empty,ValueError,KeyError,OSError,RuntimeError,TypeError):
                        result=None
                payload={'key':request['key'],'result':result}
                if publish:
                    publish(payload)
                else:
                    link.sendall((json.dumps(payload)+'\n').encode())
                continue
            if request.get('task')=='waiting':
                # The speech process is about to do something slow by itself.
                if pinned:
                    pose.close()
                    pinned=False
                if dashboard.waiting and request.get('name') in ('wait.looking','wait.checking'):
                    dashboard.waiting(request['name'],request.get('locale'),after=request.get('after',0))
                continue
            if request.get('task')=='forget':
                dashboard.clear_photo()
                continue
            epoch=handler.playback_epoch if handler else None
            def cancelled():
                return (stopping.is_set() or dashboard.paused or active()
                        or (handler and handler.playback_epoch!=epoch))
            held=retry=keep=False
            text=''
            task=request.get('task','document')
            try:
                try:
                    if request['expires']>time.monotonic() and not cancelled():
                        held=True
                        if task=='document':
                            dashboard.outbox.put(dict(kind='page_focus',key=request['key'],
                                                      expires=time.monotonic()+1))
                        if not pinned:
                            pose.callback(release)
                            try:
                                robot.hold_page_pose()
                            except RuntimeError:
                                text=("No pude confirmar que la cámara estuviera quieta. Inténtalo de nuevo."
                                      if request.get('locale','').startswith('es') else
                                      "I couldn't confirm the camera was still. Please try again.")
                                raise
                            pinned=True
                        manager.clear_move_queue()
                        dashboard.reading=task!='find'
                        dashboard.searching=task=='find'
                        if dashboard.waiting and task in ('find','document'):
                            dashboard.waiting('wait.looking',request.get('spoken') or request.get('locale'),cancelled)
                        if task=='hold':
                            text="I'll hold still for the next 30 seconds."
                            retry=True
                        elif task=='find':
                            text=search_room(request,dashboard,robot,stopping,cancelled)
                        else:
                            text,retry=read_letter(request,dashboard,robot,stopping,cancelled)
                    elif dashboard.paused:
                        text=camera_paused(request.get('locale',''))
                except (ValueError, OSError, RuntimeError, KeyError, TimeoutError, queue.Empty):
                    print('LOCAL_VIEW_FAILED',flush=True)
                finally:
                    if held and task=='document':
                        dashboard.outbox.put(dict(kind='page_focus',key=request['key'],done=True))
                if active():
                    # A safety check may also preempt an in-flight read. Do not
                    # mistake a blocked camera request for an unreadable page.
                    text=("La comprobación de seguridad sigue abierta. Dime si estás bien o necesitas ayuda."
                          if request.get('locale','').startswith('es') else
                          "A safety check is still open. Please tell me if you're okay or need help first.")
                    retry=False
                if cancelled() and isinstance(text,dict):
                    text=''
                photo=task=='document' and isinstance(text,dict)
                if photo and dashboard.page_audio is not None:
                    dashboard.page_audio.clear()
                body=text if isinstance(text,dict) else {'text':text}
                message=dict(key=request['key'],**body)
                if publish:
                    publish(message)
                else:
                    link.sendall((json.dumps(message)+'\n').encode())
                has_reply=bool(text)
                maximum=120 if photo else max(150,len(text)*.12)
                del message,body,text
                if held and task!='find' and has_reply and handler and not cancelled():
                    # Hold through Gemma generation and the last audio packet.
                    result=wait_until_spoken(handler,stopping,cancelled,link,startup=30 if photo else 7,
                                             maximum=maximum,response_audio=dashboard.page_audio if photo else None)
                    if photo:
                        print('PAGE_PLAYBACK_'+result,flush=True)
                    if photo and not cancelled() and select.select([link],[],[],0)[0]:
                        # A follow-up can arrive before playback starts.
                        # Transfer the hold without a single tracking frame.
                        keep=True
                    if retry:
                        # Don't resume idle movements while the reader adjusts the page.
                        until=time.monotonic()+(30 if task=='hold' else 15)
                        while time.monotonic()<until and not (active() or dashboard.paused or stopping.is_set()):
                            if select.select([link],[],[],.06)[0]:
                                keep=True
                                break
            except OSError:
                return
            finally:
                if not keep:
                    pose.close()
                    pinned=False
