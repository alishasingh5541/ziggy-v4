"""Keep Gemma channel markup out of Hugging Face speech and conversation history."""


def spoken_tokens(tokens):
    """Drop model-specific non-speech channels even across token boundaries."""
    return _without_section(_without_section(tokens, '<|channel>', '<channel|>'),'<think>','</think>')


def _without_section(tokens,start,end):
    hidden = False
    pending = ''
    for token in tokens:
        pending += getattr(token, 'text', token)
        while pending:
            marker = end if hidden else start
            before, found, after = pending.partition(marker)
            if found:
                if not hidden and before:
                    yield before
                pending, hidden = after, not hidden
                continue
            # Keep only a possible partial delimiter. Everything else can stream now.
            size = min(len(marker)-1, len(pending))
            while size and not pending.endswith(marker[:size]):
                size -= 1
            emit, pending = pending[:len(pending)-size], pending[len(pending)-size:]
            if emit and not hidden:
                yield emit
            break
    # Drop a truncated non-speech channel or half-written delimiter.


def tool_tokens(tokens):
    """Keep normal prose streaming. Hold only delimited calls until their end.

    A Gemma reply can escape the tag or end it like an HTML element. Only
    repair unambiguous camera and expression requests. The stock HF parser,
    schema checks and Reachy dispatch still own all execution.
    """
    import re
    opening = re.compile(r'<code\\?>')
    closing = re.compile(r'</(?:code|em|s)\\?>')
    allowed = re.compile(
        r"""(?:camera\(question=|play_emotion\(emotion=|dance\(move=)(?:'[^'<>\\\n]{1,400}'|"[^"<>\\\n]{1,400}")\)""")
    pending = ''
    in_call = None
    for piece in tokens:
        pending += piece
        while pending:
            if in_call is not None:
                end = closing.search(pending)
                if end is None:
                    break
                body = pending[:end.start()].strip()
                if in_call == '<code>' and end[0] == '</code>':
                    yield in_call + body + end[0]
                elif allowed.fullmatch(body):
                    yield '<code>' + body + '</code>'
                pending = pending[end.end():]
                in_call = None
            else:
                plain, found, rest = pending.partition('<')
                if plain:
                    yield plain
                if not found:
                    pending = ''
                    break
                pending = found + rest
                if '>' not in pending and len(pending)<16 and not pending.startswith('< '):
                    break
                begin = opening.match(pending)
                if begin:
                    in_call = begin[0]
                    pending = pending[begin.end():]
                elif end := closing.match(pending):
                    pending = pending[end.end():]
                else:
                    yield '<'
                    pending = rest
    if pending and in_call is None and not any(t.startswith(pending) for t in ('<code>', '<code\\>', '</code>')):
        yield pending


def voice_locale(text, spanish_prediction):
    """Keep names, places, numbers and short English replies in the US voice."""
    import re
    if any('\u0900' <= c <= '\u097f' for c in text):
        return 'hi_IN'
    tokens = re.findall(r"[a-záéíóúüñ]+", text.lower())
    if re.search(r'\b(?:the|you|your|please|it.s|hello|today|here|this|and|thank|i.m|what|that|yes)\b',text,re.I):
        return 'en_US'
    if (re.search(r'[¿¡]',text) or re.match(r'^(es|hola|claro|gracias|sí|buenas|buenos|de nada|son)\b',text.strip(),re.I)
            or (spanish_prediction and (len(tokens)>=6 or
                re.search(r'\b(?:una|estoy|puedes|cómo|decírmelo|alegro|tu|tus|tiene|para|con|de|el|la|las|los|hoy|mañana)\b',text,re.I)))):
        return 'es_ES'
    return 'en_US'


def main():
    from contextvars import ContextVar
    from mlx_vlm.apc import APCManager
    from speech_to_speech.cli import main as serve
    from speech_to_speech.LLM import language_model

    from speech_to_speech.TTS import qwen3_tts_handler
    from local_questions import PublicQuestions, last_question
    from intent_router import choose, device_request, public_fields, referred_object
    from page_reader import read_page
    from room_search import describe_room
    from home_actions import HomeActions, spoken_text
    from services import notice_samples
    from reminder_changes import extract_change, final_control_turn
    from voice_commands import standby_command, heard_request
    import numpy as np
    from lingua import Language, LanguageDetectorBuilder
    language_detector = LanguageDetectorBuilder.from_languages(
        Language.ENGLISH, Language.SPANISH).with_minimum_relative_distance(.18).build()
    from client import GREETING, GREETING_PROMPT

    class BriefTool(language_model.FunctionTool):
        def to_code_prompt(self, include_args_doc=True):
            # Keep the exact schema and signature. Omit the multi-page dance
            # catalog from the language model's instructions on every turn.
            return super().to_code_prompt(include_args_doc=self.name in ('camera', 'move_head', 'volume_control'))

    class HomeVoice(qwen3_tts_handler.Qwen3TTSHandler):
        def _setup_mlx(self, model_name):
            # Reuse the upstream streaming transport without allocating the
            # optional neural voice or allowing a session to switch speakers.
            self.model = None

        def _model_type(self):
            return 'custom_voice'

        def _apply_session_voice_override(self, *args, **kwargs):
            return

        def _process_custom_voice(self, text, language=None):
            # Keep the HF stream's pacing, barge-in and cancellation, but use
            # Ziggy's original system voice for predictable pronunciation.
            # The server can carry the previous language across a short reply.
            # Select on the words being spoken and default ambiguous text to English.
            locale = voice_locale(text,language_detector.detect_language_of(text)==Language.SPANISH)
            def samples():
                from local_voice import speech_segments
                for part in speech_segments(spoken_text(text)):
                    pcm = notice_samples(part,locale)
                    print('MAC_VOICE_READY',len(part),round(len(pcm)/32000,2),flush=True)
                    yield np.frombuffer(pcm, dtype='<i2').astype(np.float32)/32768, 16000, None
            yield from self._stream(samples(),label='mac_voice')

        def _language_for_utterance(self, language_code, selected_language=None):
            language = super()._language_for_utterance(language_code, selected_language)
            # A short English sentence can be too small for language detection.
            return 'english' if language in (None, 'auto') else language

    # The disabled-thinking Gemma template already includes a closed channel.
    # Keep one function-call dialect. Reachy's supported <code> syntax
    # remains available for local camera and movement requests.
    session_cache = ContextVar('session_cache', default=None)
    generate = language_model.mlx_vlm_stream_generate
    def without_channels(model, processor, *args, **options):
        bias = dict(options.pop('logit_bias', None) or {})
        for token in ('<|channel>', '<channel|>', '<|think|>', '<|tool_call>', '<tool_call|>'):
            idx = processor.tokenizer.convert_tokens_to_ids(token)
            if isinstance(idx, int) and processor.tokenizer.convert_ids_to_tokens(idx) == token:
                bias[idx] = float('-inf')
        # MLX checks the actual token prefix before any reuse. No disk cache,
        # camera data, separate sessions or safety worker share this state.
        cache = session_cache.get()
        images = args[1] if len(args)>1 else options.get('image')
        if images is None and cache is not None:
            options['apc_manager'] = cache
        return generate(model, processor, *args, **options, logit_bias=bias)

    class SpokenGemma(language_model.VisionLanguageModelHandler):
        _conversation_cache = None
        _home = None
        _keep_reply = False

        def setup(self, **kwargs):
            super().setup(**kwargs)
            # Reuse this one loaded Gemma. Serialize with local speech and
            # model work on Metal. The visual observer is a separate process.
            import speech_options
            from intent_router import help_intent, safety_reply
            from speech_to_speech.utils.mlx_lock import MLXLockContext
            def interpret(text):
                with MLXLockContext(handler_name='Ziggy voice safety',timeout=1.2) as acquired:
                    if not acquired:
                        return 'clarify'
                    return help_intent(self.model,self.processor,without_channels,text)
            speech_options.interpret_help=interpret
            def interpret_reply(text):
                with MLXLockContext(handler_name='Ziggy safety reply',timeout=1.2) as acquired:
                    if not acquired:
                        return 'unclear'
                    return safety_reply(self.model,self.processor,without_channels,text)
            speech_options.interpret_reply=interpret_reply

        def _prepare_mlx_vlm_inputs(self, prepared):
            images,prompt=super()._prepare_mlx_vlm_inputs(prepared)
            # Qwen3.5's default assistant prefix opens a non-spoken section.
            # Match the installed template's disabled-thinking suffix.
            if prompt.endswith('<|im_start|>assistant\n<think>\n'):
                prompt+='\n</think>\n\n'
            return images,prompt

        def on_session_end(self):
            self._conversation_cache = None
            heard_request.begin()
            if hasattr(self,'public_questions'):
                self.public_questions.forget()
            if self._home:
                self._home.page.clear()
            if self._home and self._home.connection:
                self._home.connection.close()
            self._home = None
            super().on_session_end()

        def _generate(self, chat, language_code, gen, ctx, runtime_config=None, response=None):
            from medication import boundary, guard, SCHEDULE
            # Use the same HF turn, cancellation, transcript and audio pipeline.
            # Never make a cloud request for an incomplete or speculative turn.
            reply = None
            import speaking
            about_speaking = speaking.request(last_question(chat)) is not None
            # What this turn says is what "say that again" repeats. An early,
            # speculative run of that very request must not replace it.
            self._keep_reply = (not language_model.is_out_of_band(response)
                                and not (about_speaking and ctx.prefetch_transaction is not None))
            if self._home:
                self._home.about_speaking = False
            if ctx.prefetch_transaction is not None and not language_model.is_out_of_band(response):
                reply = guard(last_question(chat))
            elif not language_model.is_out_of_band(response):
                question = last_question(chat)
                if question == GREETING_PROMPT:
                    from voice_commands import state
                    if state():
                        # Recover silently if the Mac reconnects during voice standby.
                        print('VOICE_STANDBY_RESTORED',flush=True)
                        return
                    reply = GREETING
                elif question:
                    if not hasattr(self, 'public_questions'):
                        self.public_questions = PublicQuestions()
                    if self._home is None:
                        # This is the same image-capable local model used for
                        # chat. The image never enters the tool parser or Gemini.
                        def read_photo(photo, locale, cancelled, *, followup=None):
                            return read_page(self.model,self.processor,without_channels,photo,locale,cancelled,
                                             followup=followup)
                        def resolve_item(question, cancelled):
                            return referred_object(self.model,self.processor,without_channels,question,cancelled)
                        def read_room(views, subject, locale, cancelled, *, sweep):
                            return describe_room(self.model,self.processor,without_channels,
                                                 views,subject,locale,cancelled,sweep=sweep)
                        self._home = HomeActions(photo_reader=read_photo,resolve_item=resolve_item,
                                                 room_reader=read_room)
                        self._home.dialog.extract=lambda q,prior,rows,cancel,now:extract_change(
                            self.model,self.processor,without_channels,q,prior,rows,cancel,now)
                        self.public_questions.waiting=self._home.waiting
                    def cancelled():
                        return self._check_stop(gen,ctx)
                    from voice_commands import needs_interpretation, open_incident, video_on_command
                    if (self._home.dialog.pending or about_speaking or standby_command(question) or video_on_command(question)
                            or needs_interpretation(question) or open_incident()):
                        if not final_control_turn(self.speculative_turns,ctx,cancelled):
                            ctx.cancelled=True
                            return
                    decision=heard_request.take(question)
                    reply=self._home.answer(question,cancelled,spoken_request=decision)
                    if reply is not None:
                        self.public_questions.forget()
                    elif not cancelled():
                        reply = self.public_questions.answer(question, cancelled, defer=True)
                    if reply is None and not cancelled():
                        # Only ambiguous turns need classification. Run it on the
                        # existing conversation worker without modifying chat
                        # history. The safety worker never waits for this choice.
                        route=choose(self.model, self.processor, without_channels, question, cancelled,
                                     has_page=self._home.page.current() is not None)
                        if not cancelled():
                            if route not in ('weather','events'):
                                self.public_questions.forget()
                            if route in ('weather','events'):
                                fields=public_fields(self.model,self.processor,without_channels,question,cancelled)
                                reply=self.public_questions.answer(question,cancelled,capability=route,fields=fields)
                            elif route=='page':
                                reply=self._home.followup(question,cancelled)
                            elif route in ('find','overview'):
                                spanish=(str(language_code).lower().startswith('es') or
                                         language_detector.detect_language_of(question)==Language.SPANISH)
                                reply=self._home.answer(question,cancelled,room=route,
                                                        room_locale='es_ES' if spanish else 'en_US')
                            elif route=='device':
                                action=device_request(self.model,self.processor,without_channels,question,cancelled)
                                # It changes something, so only the final words count.
                                if action and not final_control_turn(self.speculative_turns,ctx,cancelled):
                                    ctx.cancelled=True
                                    return
                                reply=self._home.device(action,question,cancelled)
                            elif route=='schedule_change':
                                reply=self._home.answer(question,cancelled,edit_reminder=True)
                            elif route=='medication':
                                reply=boundary(question)
                            elif route=='reminders' and not SCHEDULE.search(question):
                                reply="Would you like me to read your saved reminders? Please ask for your reminders to confirm."
                            elif route=='print':
                                reply=self._home.answer(question,cancelled,read_document=True)
                            elif route=='reminders':
                                reply=self._home.answer("What are my reminders?",cancelled)
            if ctx.interrupted or reply=='':
                return
            if reply:
                parts = iter([reply]) if isinstance(reply,str) else reply
                yield from self._stream_tokens(parts, gen, language_code or 'en', ctx, runtime_config, response)
            else:
                cacheable = (ctx.prefetch_transaction is None and not chat.image_message_ids()
                             and not language_model.is_out_of_band(response))
                if cacheable and self._conversation_cache is None:
                    self._conversation_cache = APCManager(num_blocks=64, disk=None,
                        overrides={'checkpoint_entries':3,'memory_max_gb':1.25})
                token = session_cache.set(self._conversation_cache if cacheable else None)
                try:
                    yield from super()._generate(chat, language_code, gen, ctx, runtime_config, response)
                finally:
                    session_cache.reset(token)

        def _stream_tokens(self, token_iter, *args, **kwargs):
            tokens = tool_tokens(spoken_tokens(token_iter))
            if self._home and self._keep_reply:
                tokens = self._home.remember(tokens)
            return super()._stream_tokens(tokens, *args, **kwargs)

    # The pinned HF registry resolves this handler by module name at startup.
    # Keep this adaptation in the isolated local server process only.
    # The server looks up supported language IDs in its handler's module.
    HomeVoice.__module__ = qwen3_tts_handler.__name__
    SpokenGemma.__module__ = language_model.__name__
    language_model.FunctionTool = BriefTool
    language_model.mlx_vlm_stream_generate = without_channels
    qwen3_tts_handler.Qwen3TTSHandler = HomeVoice
    language_model.VisionLanguageModelHandler = SpokenGemma
    from speech_options import install
    install()
    serve()


if __name__ == '__main__':
    main()
