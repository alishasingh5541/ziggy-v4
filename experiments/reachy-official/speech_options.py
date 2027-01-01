"""Install adapters in the private speech process, never in the vendor package."""
import os
import time
import sys
from types import SimpleNamespace
from pathlib import Path

import session_controls as choices


def whisper_text(audio, location, *, force_hindi=False, english_retry=False):
    """One local, stateless decode. Never resolve a name or send audio to a service."""
    import numpy as np
    audio=np.asarray(audio,dtype=np.float32)
    if len(audio)<1600 or not np.isfinite(audio).all() or float(np.sqrt(np.mean(audio**2)))<.001:
        return SimpleNamespace(text='',language=None)
    # The login installation already includes these offline packages in the
    # vision environment. Append only as a fallback, so HF's MLX stays first.
    venv=choices.VLM/'.venv/lib'/f'python{sys.version_info.major}.{sys.version_info.minor}'/'site-packages'
    if str(venv) not in sys.path:
        sys.path.append(str(venv))
    import mlx_whisper
    if not Path(location).is_dir():
        raise ValueError('The local speech model is missing')
    row=mlx_whisper.transcribe(audio,path_or_hf_repo=str(location),
        language='en' if english_retry else ('hi' if force_hindi else None),task='transcribe',temperature=0.,
        condition_on_previous_text=False,no_speech_threshold=.6,verbose=None)
    parts=[s for s in row.get('segments',()) if s.get('text','').strip()]
    text=row['text'].strip()[:1000]
    if parts and all(s.get('no_speech_prob',0)>.65 or s.get('avg_logprob',0)<-1.05
                     or s.get('compression_ratio',0)>2.4 for s in parts):
        text=''
    return SimpleNamespace(text=text,language=row.get('language'))


def include_devanagari(pattern):
    """HF's generic speech filter drops vowel marks, virama and sentence stops.

    Extend its existing exclusion class in this Python process only. Keep the
    upstream punctuation, emoji, code and tool handling intact.
    """
    import re
    if not pattern.search('ा'):
        return pattern
    if not pattern.pattern.startswith('[^'):
        raise RuntimeError('Unsupported local speech filter')
    return re.compile(r'[^\u0900-\u097f'+pattern.pattern[2:],pattern.flags)


# Set once by the loaded conversation model in this local speech process.
# The STT callback handles only final, ambiguous microphone turns.
interpret_help=None
# The same model, for an answer to an open safety question.
interpret_reply=None


def filter_voice(event, retry_wake=None):
    import voice_commands as voice
    text=getattr(event,'text',None)
    final=event.tag=='transcription'
    if final:
        voice.heard_request.begin()
    heard=time.time()
    verdict=None
    if text and final and interpret_help and voice.needs_interpretation(text):
        try:
            verdict=interpret_help(text)
        except Exception as exc:
            print('LOCAL_HELP_UNAVAILABLE',type(exc).__name__,flush=True)
            verdict='clarify'
        if verdict in ('help','clarify') and (verdict=='help' or not voice.state()):
            voice.heard_request.remember(text,verdict,heard)
            print('LOCAL_HELP_DECISION',verdict,flush=True)
            return event
    if text and final and verdict is None and interpret_reply and voice.needs_judging(text):
        # Possible distress was ruled out above, or no distress word was heard.
        # "Yeah, I just dropped my pen" is an answer, whatever its wording.
        incident=voice.open_incident()
        try:
            verdict=interpret_reply(text)
        except Exception as exc:
            print('LOCAL_REPLY_UNAVAILABLE',type(exc).__name__,flush=True)
            verdict='unclear'
        print('LOCAL_REPLY_DECISION',verdict,flush=True)
        if incident and verdict in ('okay','help'):
            voice.heard_request.remember(text,verdict,heard,incident)
        return event
    if voice.allow_transcript(text or '', final=final):
        return event
    if final and retry_wake and voice.recheck_wake(text or ''):
        # In standby, Whisper sometimes detects a different language on very
        # short turns. Keep the original local result for help. A second decode
        # can only recover a direct wake, never a chat request or tool call.
        try:
            second=retry_wake()
            if second and voice.standby_command(second)=='wake' and voice.state():
                print('LOCAL_WAKE_RECOVERED',flush=True)
                return event.model_copy(update={'text':'Ziggy, wake up.', 'language_code':'en-auto'})
        except Exception as exc:
            print('LOCAL_WAKE_RETRY_FAILED',type(exc).__name__,flush=True)
    if final:
        print('LOCAL_STANDBY_FILTERED',flush=True)
    # HF closes an empty final turn without adding it to history.
    return event.model_copy(update={'text':''})


def install():
    """Use the HF turn lifecycle for both recognizers, including cancellation."""
    from speech_to_speech.LLM import utils
    utils.SPEECHABLE_PATTERN=include_devanagari(utils.SPEECHABLE_PATTERN)
    from speech_to_speech.STT import parakeet_tdt_handler as pk
    from speech_to_speech.STT import mlx_audio_whisper_handler as wh
    from speech_to_speech.utils.mlx_lock import MLXLockContext
    import numpy as np

    class VoiceGate:
        def process(self, vad_audio):
            for event in super().process(vad_audio):
                retry=getattr(self,'retry_wake',None)
                yield filter_voice(event,(lambda:retry(vad_audio.audio)) if retry else None)

    class Parakeet(VoiceGate,pk.ParakeetTDTSTTHandler):
        pass

    class Whisper(VoiceGate,wh.MLXAudioWhisperSTTHandler):
        def retry_wake(self,audio):
            if not 4800 <= len(audio) <= 80000:
                return ''
            audio=np.asarray(audio,dtype=np.float32)
            if not np.isfinite(audio).all() or float(np.sqrt(np.mean(audio**2)))<.003:
                return ''
            with MLXLockContext(handler_name='Ziggy wake verification',timeout=.5) as acquired:
                if acquired:
                    return whisper_text(audio,self.model_name,english_retry=True).text
            return ''

        def setup(self, model_name=None, language=None, gen_kwargs=None):
            root=choices.whisper_path()
            if not root or Path(model_name).resolve()!=root.resolve():
                raise ValueError('Choose the installed Whisper snapshot')
            self.model_name=str(root)
            self.gen_kwargs={}
            self.last_language=None
            self.start_language='auto'
            hindi=os.environ.get('ZIGGY_RECOGNIZER')=='whisper_hi'
            self.model=SimpleNamespace(generate=lambda audio, **kw:whisper_text(
                audio,root,force_hindi=hindi))
            # Force a real offline load before the greeting. Any startup failure
            # reaches the launcher's existing fallback instead of a silent mic.
            with MLXLockContext(handler_name=self.__class__.__name__):
                self.model.generate(np.zeros(16000,dtype=np.float32)+.0015)

    Parakeet.__module__=pk.__name__
    Whisper.__module__=wh.__name__
    pk.ParakeetTDTSTTHandler=Parakeet
    wh.MLXAudioWhisperSTTHandler=Whisper
