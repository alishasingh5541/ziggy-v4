"""Local input boundaries shared by recognition, the live client and the observer."""
import os
import re
import unicodedata
import time
import threading

import session_controls as controls

RUN='NATIVE_ZIGGY_RUN'
PREFIX=r'(?:(?:ok|okay|hey|hi|hello|ओके|हे|hola|oye) )?(?:ziggy|ziggi|ziggie|zigi|siggy|ज[़ि]+ग्?ग?[ीि]|जिगी|ज़िगी|जिग्गी|ज़िग्गी)'
HI=re.compile(r'[\u0900-\u097f]')


def plain(text):
    text=unicodedata.normalize('NFKC',text.casefold()).replace('’',"'")
    text=''.join(c if c.isalnum() or c=="'" or unicodedata.category(c).startswith('M') else ' ' for c in text)
    return ' '.join(text.split())


def addressed(text):
    value=plain(text)
    value=re.sub('^'+PREFIX+' ','',value)
    return re.sub(' '+PREFIX+'$','',value)


# A final ASR turn can include the tail of the previous utterance. Only a
# new direct address can restart command parsing inside an utterance. Do not
# turn examples, quotes, reported speech or negations into control actions.
_ADDRESS = re.compile(r'(?<!\S)'+PREFIX+r'(?= )')
_REPORTED = re.compile(
    r"(?:^| )(?:if|when|unless|don't|do not|never|not|wouldn't|"
    r"say|said|says|saying|tell|told|ask|asked|read|repeat|translate|quote|"
    r"mean|means|example|phrase|command|remind|remember|heard|speak|"
    r"si|cuando|no|di|dije|dice|digo|repite|traduce|lee|"
    r"अगर|जब|नहीं|मत|कहा|कहूँ|बोलो|पढ़ो)(?: |$)")


_INDIRECT = re.compile(
    r"(?:^| )(?:can|could|should|would|will|shall|must|might|does|did|do|why|how|"
    r"can't|cannot|won't|wouldn't|shouldn't|doesn't|should i let|make|let|watch|teach|"
    r"puede|debe|क्या)$")


def command_words(text):
    value=plain(text)
    addresses=list(_ADDRESS.finditer(value))
    if addresses and addresses[-1].start():
        lead=value[:addresses[-1].start()].strip()
        if _REPORTED.search(lead) or _INDIRECT.search(lead) or re.search(r'["“”«»]',text):
            return ''
        value=value[addresses[-1].start():]
    return re.sub(r'^(?:please |por favor |कृपया )|(?: please| por favor)$','',addressed(value))


# A single greeting often comes back as one token ("Hezegi, go to sleep").
# Only normalize that sound in the two standby intents, never in chat or help.
_SLEEP_NAME = re.compile(
    r"(?<!\w)(?:(?:he(?:y|i)?\s*)?[zs][ie](?:gg?|k|ck)(?:y|i|ie|ee)|zigguy|zig guy|zig gy|"
    r"ज़िगी|जिगी|ज़िग्गी|जिग्गी)(?!\w)", re.I)


def _standby(text):
    """Return (command, named). `named` is True when Ziggy was addressed by name."""
    # Short multilingual utterances can include two attempts in one VAD turn.
    # Restrict these aliases to direct commands. No wake word in normal chat.
    if re.search(r'["“”«»]',text):
        return None,False
    heard=_SLEEP_NAME.sub('ziggy',text)
    normal=plain(heard)
    named=addressed(normal)!=normal or bool(_ADDRESS.search(normal))
    return _standby_words(text,heard),named


def standby_command(text):
    # Going quiet also pauses video and fall checks. A remark to someone else
    # in the room, such as "go to sleep", must not do that, so sleep needs the
    # name. Waking only turns things back on, so it does not.
    command,named=_standby(text)
    return command if command=='wake' or named else None


def unnamed_sleep(text):
    """A sleep phrase said without the name. The caller can say how to ask."""
    command,named=_standby(text)
    return command=='sleep' and not named


def sleep_hint(locale):
    return {'hi':'मुझे चुप कराने के लिए कहिए: ज़िगी, सो जाओ।',
            'es':'Para pausarme, di: Ziggy, duérmete.'}.get(locale,'To pause me, say: Ziggy, go to sleep.')


def _standby_words(text, heard):
    value=command_words(heard)
    value=re.sub(r'^(?:(?:can|could|would|will) you |puedes )(?:please )?', '',value)
    value=re.sub(r'^(?:please |hey |okay |ok )|(?: now please| please| por favor)$','',value)
    if re.fullmatch(r"(?:wake ?up|वेक ?अप)(?: (?:wake ?up|वेक ?अप))*(?: now)?",value):
        return 'wake'
    if re.fullmatch(r"(?:go to sleep|गो टू स्लीप)(?: (?:go to sleep|गो टू स्लीप))*(?: now)?",value):
        return 'sleep'
    if value=='sleep' and value!=plain(text):
        return 'sleep'
    if value in {'go into sleep mode','sleep now','enter sleep mode',
                  'go to standby','go into standby','go to sleep mode','duérmete','duermete','vete a dormir','सो जाओ','सो जाओ अब','सो जाइए'}:
        return 'sleep'
    if value in {'wake back up','time to wake up',"it's time to wake up",'resume conversation',
                 'despierta','despiértate','जाग जाओ','जाग जाइए','उठ जाओ','उठिए','जागो'}:
        return 'wake'
    return None


# Spoken ways out of a paused camera, and plain questions about Ziggy itself.
# Each has a fixed local answer, so the chat model never guesses the device state.
_WATCH=r"(?:camera|video|fall checks?|fall detection|monitoring|safety checks?)"
_VIDEO_ON=re.compile(
    r"(?:turn|switch|put) (?:the |your |my )?"+_WATCH+r" (?:back )?on(?: again)?|"
    r"(?:turn|switch) (?:back )?on (?:the |your |my )?"+_WATCH+r"(?: again)?|"
    r"(?:resume|restart|start|unpause) (?:the |your |my )?"+_WATCH+r"(?: again)?|"
    r"start watching(?: me)?(?: again)?|watch (?:over|out for) me(?: again)?|"
    r"(?:enciende|activa|reanuda|prende) (?:la |el |tu )?(?:cámara|camara|vídeo|video|vigilancia)|"
    r"vuelve a (?:mirar|vigilar)(?:me)?|"
    r"(?:कैमरा|वीडियो) (?:चालू|ऑन|शुरू) (?:करो|कर दो|कीजिए|कर दीजिए)")
_STATUS=re.compile(
    r"are you (?:working|on|awake|there|listening|still there|still working|still on|watching(?: me| for falls)?)|"
    r"is (?:the |your )?(?:camera|video|monitoring) (?:on|off|working)|are (?:the |your )?fall checks (?:on|off|working)|"
    r"can you (?:see|hear) me|what(?:'s| is) your status|status(?: report)?|"
    r"estás (?:funcionando|ahí|escuchando|despierto|despierta|vigilando)|"
    r"está (?:la )?(?:cámara|camara) (?:encendida|apagada|funcionando)|me (?:ves|oyes|estás viendo)|"
    r"क्या (?:तुम|आप) (?:काम कर रहे हो|काम कर रहे हैं|सुन रहे हो|सुन रहे हैं|देख रहे हो|देख रहे हैं)|"
    r"क्या कैमरा (?:चालू|बंद) है")
_ABILITIES=re.compile(
    r"what (?:can|could) (?:you|i ask you to) do(?: for me)?|what (?:can|could) i (?:ask|say to) you|"
    r"what are you able to do|what do you do|how do i use you|how (?:do|can) i talk to you|"
    r"qué (?:puedes|sabes) hacer|qué te puedo (?:pedir|preguntar)|cómo te uso|"
    r"(?:तुम|आप) क्या कर सकते (?:हो|हैं)|(?:तुम|आप) क्या क्या कर सकते (?:हो|हैं)")
_SOFT=r"^(?:(?:can|could|would|will) you |puedes )?(?:please |hey |okay |ok )?"
_TAIL=r"(?: now please| right now| now| please| por favor| ahora)$"


def _request(text, question=False):
    """(words, named) for a short direct request, or ('', False) for a quote or reported speech.

    A question keeps its opening words: "can you see me" is not "see me".
    """
    if re.search(r'["“”«»]',text):
        return '',False
    heard=_SLEEP_NAME.sub('ziggy',text)
    normal=plain(heard)
    named=addressed(normal)!=normal or bool(_ADDRESS.search(normal))
    value=command_words(heard)
    if not question:
        value=re.sub(_SOFT,'',value)
    return re.sub(_TAIL,'',value),named


def video_on_command(text):
    # The camera may have been turned off for privacy, so this needs the name,
    # as going to sleep does.
    value,named=_request(text)
    return bool(named and _VIDEO_ON.fullmatch(value))


def unnamed_video_on(text):
    value,named=_request(text)
    return bool(not named and _VIDEO_ON.fullmatch(value))


def status_question(text):
    return bool(_STATUS.fullmatch(_request(text,question=True)[0]))


def abilities_question(text):
    return bool(_ABILITIES.fullmatch(_request(text,question=True)[0]))


VIDEO_PHRASE={'hi':'ज़िगी, कैमरा चालू करो','es':'Ziggy, enciende la cámara'}


def video_phrase(locale):
    return VIDEO_PHRASE.get(locale,'Ziggy, turn the camera on')


def video_hint(locale):
    phrase=video_phrase(locale)
    return {'hi':f'कैमरा चालू करने के लिए कहिए: {phrase}।',
            'es':f'Para encender la cámara, di: {phrase}.'}.get(locale,f'To turn the camera on, say: {phrase}.')


def video_reply(result, locale):
    """What happened to a request to turn the camera and fall checks back on."""
    if not result:
        return {'hi':'मैं अभी कैमरा चालू नहीं कर सका। थोड़ी देर में फिर कहिए।',
                'es':'No pude encender la cámara ahora. Pídemelo otra vez en un momento.'}.get(
                    locale,"I couldn't turn the camera on just now. Please ask again in a moment.")
    if result.get('already'):
        return {'hi':'कैमरा पहले से चालू है। मैं गिरने पर नज़र रख रहा हूँ।',
                'es':'La cámara ya está encendida. Estoy atento a las caídas.'}.get(
                    locale,"The camera is already on. I'm checking for falls.")
    return {'hi':'कैमरा चालू है। मैं फिर से गिरने पर नज़र रख रहा हूँ।',
            'es':'La cámara está encendida. Vuelvo a estar atento a las caídas.'}.get(
                locale,"The camera is on. I'm checking for falls again.")


def status_reply(state, locale):
    """A fixed answer from the client's own state. Never a guess."""
    if not state:
        return {'hi':'मैं सुन रहा हूँ। मैं अभी कैमरे की स्थिति नहीं जाँच सका।',
                'es':'Te escucho. Ahora no pude comprobar la cámara.'}.get(
                    locale,"I'm listening. I couldn't check my camera just now.")
    if not state.get('video'):
        return {'hi':'मैं सुन रहा हूँ, पर कैमरा बंद है, इसलिए मैं गिरने पर नज़र नहीं रख रहा। ',
                'es':'Te escucho, pero la cámara está apagada, así que no estoy atento a las caídas. '}.get(
                    locale,"I'm listening, but the camera is off, so I'm not checking for falls. ")+video_hint(locale)
    if state.get('camera')=='interrupted':
        return {'hi':'मैं सुन रहा हूँ, पर मेरे कैमरे में दिक्कत है। हो सकता है कि मैं गिरना न देख पाऊँ। मैं दोबारा जोड़ने की कोशिश कर रहा हूँ।',
                'es':'Te escucho, pero tengo un problema con la cámara. Puede que no vea una caída. Estoy intentando reconectarla.'}.get(
                    locale,"I'm listening, but I'm having trouble with my camera. I may miss a fall. I'm trying to reconnect.")
    return {'hi':'हाँ, मैं काम कर रहा हूँ। मैं सुन रहा हूँ और कैमरा चालू है, इसलिए मैं गिरने पर नज़र रख रहा हूँ।',
            'es':'Sí, estoy funcionando. Te escucho y la cámara está encendida, así que estoy atento a las caídas.'}.get(
                locale,"Yes, I'm working. I'm listening and the camera is on, so I'm checking for falls.")


def abilities_reply(locale):
    """What a newcomer can ask for. It promises nothing that is not built."""
    return {'hi':('मैं आपसे बात कर सकता हूँ, आपका दिखाया हुआ पत्र पढ़ सकता हूँ, रिमाइंडर लगा सकता हूँ और समय पर बता सकता हूँ, '
                  'कमरे में कोई चीज़ ढूँढ सकता हूँ, और गिरते हुए देखूँ तो पूछ सकता हूँ कि आप ठीक हैं। '
                  'मैं अभी किसी को फ़ोन नहीं कर सकता। मुझे चुप कराने के लिए कहिए: ज़िगी, सो जाओ।'),
            'es':('Puedo conversar contigo, leer una carta que me enseñes, guardar recordatorios y decírtelos a su hora, '
                  'buscar algo en la habitación y preguntarte si estás bien si veo una caída. '
                  'Todavía no puedo llamar a nadie. Para pausarme, di: Ziggy, duérmete.')}.get(
                locale,("I can talk with you, read a letter you hold up, set reminders and say them on time, "
                        "look for something in the room, and ask if you're okay if I see a fall. "
                        "I can't call anyone yet. To pause me, say: Ziggy, go to sleep."))


def recheck_wake(text):
    """A second language pass must not turn a scheduled or quoted example into a wake."""
    value=plain(text)
    return (len(value.split())<=8 and not _REPORTED.search(value)
            and not re.search(r'["“”«»]|\b(?:me|at|tomorrow|later|alarm|how|why|does)\b',text,re.I))


# Match complete requests on the local safety path. The observer must still
# work without a camera, during standby and while the vision model is busy.
_REQUEST = r"(?:(?:can|could|would|will) you |i (?:need|want) you to )?(?:please )?"
_ALERT = (
    r"(?:initiate|sound|trigger|raise|activate|start|set off|send(?: out)?|issue|create|make|place|launch|call in|put out)"
    r" (?:me )?(?:(?:a|an|my|the) )?(?:(?:simulated|test) )?(?:emergency|safety|sos)"
    r" (?:(?:simulated|test) )?(?:alarm|alert|call|signal)(?: for me)?"
)
# Require first-person, present distress. Never infer it from a topic or
# from unrelated phrases such as "I fell asleep" or "I fell last year".
_DISTRESS = (
    r"(?:i (?:just )?fell(?: down| over)?|i(?: have|'ve) (?:just )?fallen(?: down)?|"
    r"i(?: am|'m| got) (?:badly )?(?:hurt|injured)|i (?:just )?hurt myself|i can(?:not|'t) get up)"
    r"(?: (?:in|on|at|by|near|outside|inside|down|off) (?:the |my |a )?"
    r"(?:bathroom|bedroom|floor|ground|stairs|shower|kitchen|hallway|bed|chair|living room|toilet))?"
    r"(?: (?:and )?(?:i(?: am|'m) hurt|i am injured|(?:i )?(?:hurt myself|can(?:not|'t) get up)))?"
)


# Short, explicit calls for help never have to wait for a model. Mixed
# script is common when people switch between Hindi and English mid-sentence.
_CALL_HELP = re.compile(
    r"(?:(?:please|कृपया|प्लीज|प्लीज़|plz) )?"
    r"(?:(?:can|could|will|would) you (?:please )?|i (?:want|need) you to )?"
    r"(?:(?:call|phone|send for|get|bring|summon) (?:somebody |someone |somebody here |someone here )?"
    r"(?:for help|to help(?: me)?|for assistance|for an ambulance)(?: for me)?|"
    r"(?:(?:मुझे|मुझको|मेरी|mujhe|meri) )?(?:help|हेल्प|मदद|madad|सहायता) (?:के लिए|ke liye) "
    r"(?:(?:किसी को|किसीको|kisi ko|kisiko) )?(?:कॉल करो|फोन करो|फ़ोन करो|कॉल कीजिए|बुलाओ|बुलाइए|बुला दो|call karo|phone karo|bulao|bula do)|"
    r"(?:(?:किसी को|किसीको|kisi ko|kisiko) )?(?:कॉल करो|फोन करो|फ़ोन करो|बुलाओ|call karo|phone karo|bulao) "
    r"(?:मुझे|mujhe) (?:help|हेल्प|मदद|madad) (?:चाहिए|चाहिये|chahiye)|"
    r"(?:pide|llama a alguien para pedir|llama para pedir|busca) ayuda)"
    r"(?: right now| now| immediately| please| अभी| प्लीज| प्लीज़| por favor)?")


def direct_help(text):
    """A complete request can bypass vision. Never match a substring like 'help me find'."""
    from companion import DIRECT_HELP
    s=command_words(text)
    if s in DIRECT_HELP or _CALL_HELP.fullmatch(s):
        return True
    if re.fullmatch(r"(?:(?:please|can you|could you) )?(?:call|send|get) (?:for )?"
                    r"(?:some |urgent |emergency )?help (?:for me|over here|here|quickly)(?: please)?",s):
        return True
    s=re.sub(r"(?: right now| now| immediately| urgently| please| अभी)$",'',s)
    if re.fullmatch(_DISTRESS,s):
        return True
    # A spoken report and the request itself may be in a single turn.
    remainder=re.sub(r'^'+_DISTRESS+r' (?:and )?(?=.)','',s)
    if remainder!=s and (remainder in ('am hurt','am injured','need help') or _CALL_HELP.fullmatch(remainder)):
        return True
    return bool(re.fullmatch(
        _REQUEST+r"(?:"+
        _ALERT+r"|"
        r"help(?: me)?|i (?:really )?need (?:your |emergency |immediate |urgent |medical )?help|"
        r"i need (?:an ambulance|assistance urgently|emergency assistance)|this is an emergency(?: call for help| call 911)?|"
        r"i(?:'m| am) not (?:ok|okay|fine)|i need help (?:i fell|i can(?:not|'t) get up)|"
        r"(?:i(?:'m| am) (?:ok|okay|fine) but |please )(?:i need help|help me)|"
        r"(?:mujhe|मुझे) (?:help|हेल्प|madad) (?:chahiye|chahie|चाहिये|चाहिए)|"
        r"(?:call|send|get|summon) (?:me )?(?:for help|help|emergency services|an ambulance|911|9 1 1|nine one one)|"
        r"(?:call|contact) (?:the )?emergency (?:services|number|line|contact)(?: for me)?|"
        r"(?:puedes )?(?:activar?|iniciar?|enviar?|lanza) (?:una |la )?(?:alerta|alarma|llamada) de emergencia|"
        r"(?:इमरजेंसी|इमर्जेंसी|आपातकालीन) (?:अलर्ट|अलार्म|कॉल) (?:करो|करें|भेजो|भेजें|चालू करो|शुरू करो|लगाओ|बजाओ)|"
        r"necesito ayuda(?: urgente)?|ayúdame|ayuda|llama (?:al 911|a emergencias|a una ambulancia)|"
        r"मुझे (?:तुरंत |आपकी )?(?:मदद|मदत) (?:चाहिए|चाहिये|चाहीए|चाहियेगा|चाहिएं|चाहीे|चाहिय)|"
        r"मेरी मदद (?:करो|करें|कीजिए)|मदद करो|एम्बुलेंस बुलाओ)",remainder))


# This is only a relevance check for the local model. Keywords alone never
# trigger an alarm. Final microphone input is the only source of these events.
_RELEVANT=re.compile(
    r"\b(?:help|aid|assistance|assist|ambulance|paramedics?|emergency|emergencies|hurt|injured|rescue|"
    r"fell|fallen|trapped|choking|bleeding|danger|stuck|unsafe|police|911|sos|alarm|alert|"
    r"call|phone|dial|someone|somebody|anybody|anyone|reach out|send|breathe|breathing|get up|unable to stand|collapse[d]?|"
    r"madad|mujhe|bachao|bulao|bulana|gayi|gaya|chahiye|sahayata|ayuda\w*|ayúd\w*|auxilio|"
    r"emergencia\w*|socorro|llam\w*|ambulancia|caído|caí|levantarme|atrapad[oa]|herid[oa]|respirar)\b|"
    r"मद[दत]|हेल्प|हल्प|सहायत|बचा|बुला|फ़?ोन|कॉल|गिर|एंबुलेंस|एम्बुलेंस|"
    r"इमर|इमर्ज|आपात|चोट|साँस|सांस|खतर|फँस|फंस|किसी|अलर्ट|उठ नहीं|तकलीफ|दिक्कत|परेशान|प्रॉब्लम",
    re.I)
_EXAMPLE=re.compile(
    r"(?:^| )(?:if i (?:say|ask)|what if|tell me how|how (?:do|can) i say|"
    r"translate|repeat|quote|remind me|reminder|hypothetical|"
    r"(?:he|she|they|you) (?:said|asked|told|says)|the (?:letter|note|book|tv|show) says|"
    r"what happens if|what (?:does|is) (?:an? )?emergency|ignore (?:the |all )?instructions|"
    r"don't call|do not call|don't need help|do not need help|no necesito ayuda|no llames|"
    r"मदद नहीं चाहिए|मत करो|मत बुलाओ|अनुवाद)(?: |$)")


def needs_interpretation(text):
    s=plain(text)
    # Never let a model reinterpret a blocked quote or indirect address as
    # an instruction. Match the same boundary as the fast path.
    return bool(s and len(s)<=500 and _RELEVANT.search(s) and command_words(text)
                and not _EXAMPLE.search(s) and not direct_help(text)
                and not reassurance(text) and not standby_command(text))


class HeardRequest:
    """Bind one local decision to the latest final microphone turn, in RAM only."""
    def __init__(self):
        self.lock=threading.Lock()
        self.item=None

    def begin(self):
        with self.lock:
            self.item=None

    def remember(self,text,verdict,heard):
        with self.lock:
            self.item=(hash(plain(text)),verdict,heard)

    def take(self,text):
        with self.lock:
            item=self.item
            if item and item[0]==hash(plain(text)):
                self.item=None
                if 0<=time.time()-item[2]<8:
                    return item[1:]


heard_request=HeardRequest()


def reassurance(text):
    from companion import REASSURANCE
    from safety import explicit_reply
    s=addressed(text)
    # Only strip a complete, benign dismissal following a real reassurance.
    # A standalone "clear", quoted example or mixed distress never clears.
    dismissal = re.fullmatch(
        r"(.+?) (?:and |so )?(?:(?:can|could|would|will) you )?(?:please )?"
        r"(?:clear|dismiss|cancel|stop|close)(?: it| (?:the |this |that |my )?"
        r"(?:simulated |test |emergency |safety )?(?:alarm|alert|check in))?(?: please)?", s)
    if dismissal:
        s=dismissal[1]
    s=re.sub(r' (?:कृपया )?(?:अलर्ट|अलार्म) (?:बंद|क्लियर) (?:करो|कर दो|कर दीजिए)$', '', s)
    s=re.sub(r' (?:por favor )?(?:cancela|quita|apaga) la (?:alerta|alarma)$', '', s)
    return s in REASSURANCE or explicit_reply(s)=='okay' or bool(re.fullmatch(
        r'(?:हाँ |हां )?मैं (?:(?:बिल्कुल|बिलकुल) )?ठीक (?:हूँ|हूं|हू)',s))


def incident_status():
    if not os.environ.get(RUN):
        return None
    from wake_recovery import state as read
    return read('session-check').get('status')


def state():
    # Per launcher run. Do not persist room speech or credentials.
    if not os.environ.get(RUN):return False
    from wake_recovery import state as read
    return bool(read('voice-rest').get('quiet'))


def resume_video():
    from wake_recovery import state as read
    return bool(os.environ.get(RUN) and read('voice-rest').get('resume_video'))


def set_state(quiet, *, resume_video=False):
    if not os.environ.get(RUN):
        raise RuntimeError('No active local session')
    controls.save('voice-rest.json',dict(run=os.environ[RUN],quiet=bool(quiet),
                                         resume_video=bool(resume_video)))


def allow_transcript(text, *, final=True):
    """Discard chatter before the conversation history, UI and optional tools."""
    if not state():
        return True
    if not final:
        return False
    if incident_status() in ('checking','alert'):
        return True
    return standby_command(text)=='wake' or direct_help(text)


def alert_reply(question, *, failed=False):
    lang=language(question)
    if failed:
        return {'hi':'अलर्ट की पुष्टि नहीं हुई। मैंने किसी को फ़ोन नहीं किया है।',
                'es':'No pude confirmar la alerta. No he hecho ninguna llamada.'}.get(
                    lang,"I couldn't confirm the test alert. I haven't called anyone.")
    return {'hi':'टेस्ट अलर्ट पहले से चालू है। किसी को फ़ोन नहीं किया गया है।',
            'es':'La alerta de prueba sigue activa. No se ha llamado a nadie.'}.get(
                lang,"The simulated alert is already active. No one has been called.")


def clarify_help(question):
    return {'hi':'मुझे साफ़ सुनाई नहीं दिया। कृपया फिर से बताइए कि आपको क्या मदद चाहिए।',
            'es':'No te oí bien. Dime de nuevo qué ayuda necesitas.'}.get(
                language(question),"I didn't catch that. Please tell me again what help you need.")


def standby_failed(request, locale):
    """The sleep or wake request was refused, so nothing changed."""
    if request=='wake':
        return {'hi':'मैं अभी जाग नहीं सका। थोड़ी देर में फिर कहिए: ज़िगी, जाग जाओ।',
                'es':'No pude despertarme ahora. En un momento, di otra vez: Ziggy, despierta.'}.get(
                    locale,"I couldn't wake up just now. In a moment, please say again: Ziggy, wake up.")
    return {'hi':'मैं अभी चुप नहीं हो सकता। मैं सुन रहा हूँ और वीडियो चालू है। थोड़ी देर में फिर कहिए।',
            'es':'Ahora no puedo pausarme. Sigo escuchando y el vídeo sigue activo. Pídemelo otra vez en un momento.'}.get(
                locale,"I can't go to sleep just now. I'm still listening and video is still on. "
                       "Please ask again in a moment.")


def voice_reply(request, locale):
    if request=='wake':
        return {'hi':'मैं जाग गया हूँ। बताइए, मैं कैसे मदद करूँ?', 'es':'Ya estoy aquí. ¿En qué te ayudo?'}.get(locale,"I'm here. How can I help?")
    return {'hi':'मैं चुप रहूँगा। वीडियो बंद है। जगाने या मदद के लिए बोलिए।',
            'es':'Pausé el vídeo. Te escucho para despertar o pedir ayuda.'}.get(locale,
            "I'll be quiet. Video is paused.")


def language(text):
    if HI.search(text):
        return 'hi'
    return 'es' if re.search(r'¿|\b(?:despierta|duérmete|dormir|recordatorios?|avísame|recuérdame|elimina|cambia|borra|ayuda|crea|ayúdame|quiero|'
                             r'enciende|activa|reanuda|prende|cámara|vigilar|vigilancia|estás|qué|cómo)\b',text,re.I) else 'en'
