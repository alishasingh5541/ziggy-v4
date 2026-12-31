"""Fixed sentences Ziggy says without the conversation model, in one place.

A sentence here is spoken exactly as written. Keeping them together means
a speaker of each language can check the wording in one file, and a test
can check that every sentence exists in every language and that none of
them sends the listener to a screen.

Not everything is here yet. Reminder read-backs, the reminder list, the
page reader and the safety prompts under vlm/ still hold their own wording.

Run this file to print every sentence as a sheet for review.
"""

LANGUAGES = ('en', 'es', 'hi')

TEXT = {
    # Sleep and wake
    'sleep.how': {
        'en': 'To pause me, say: Ziggy, go to sleep.',
        'es': 'Para pausarme, di: Ziggy, duérmete.',
        'hi': 'मुझे चुप कराने के लिए कहिए: ज़िगी, सो जाओ।',
    },
    'sleep.done': {
        'en': "I'll be quiet. Video is paused.",
        'es': 'Pausé el vídeo. Te escucho para despertar o pedir ayuda.',
        'hi': 'मैं चुप रहूँगा। वीडियो बंद है। जगाने या मदद के लिए बोलिए।',
    },
    'sleep.refused': {
        'en': "I can't go to sleep just now. I'm still listening and video is still on. Please ask again in a moment.",
        'es': 'Ahora no puedo pausarme. Sigo escuchando y el vídeo sigue activo. Pídemelo otra vez en un momento.',
        'hi': 'मैं अभी चुप नहीं हो सकता। मैं सुन रहा हूँ और वीडियो चालू है। थोड़ी देर में फिर कहिए।',
    },
    'wake.done': {
        'en': "I'm here. How can I help?",
        'es': 'Ya estoy aquí. ¿En qué te ayudo?',
        'hi': 'मैं जाग गया हूँ। बताइए, मैं कैसे मदद करूँ?',
    },
    'wake.refused': {
        'en': "I couldn't wake up just now. In a moment, please say again: Ziggy, wake up.",
        'es': 'No pude despertarme ahora. En un momento, di otra vez: Ziggy, despierta.',
        'hi': 'मैं अभी जाग नहीं सका। थोड़ी देर में फिर कहिए: ज़िगी, जाग जाओ।',
    },
    # On a wake request, followed by camera.how.
    'head.stuck': {
        'en': "I couldn't move my head. Video is paused.",
        'es': 'No pude mover la cabeza. El vídeo sigue en pausa.',
        'hi': 'सिर नहीं हिल सका। वीडियो अभी बंद है।',
    },
    # Camera
    'camera.phrase': {
        'en': 'Ziggy, turn the camera on',
        'es': 'Ziggy, enciende la cámara',
        'hi': 'ज़िगी, कैमरा चालू करो',
    },
    # {phrase} is camera.phrase.
    'camera.how': {
        'en': 'To turn the camera on, say: {phrase}.',
        'es': 'Para encender la cámara, di: {phrase}.',
        'hi': 'कैमरा चालू करने के लिए कहिए: {phrase}।',
    },
    'camera.on': {
        'en': "The camera is on. I'm checking for falls again.",
        'es': 'La cámara está encendida. Vuelvo a estar atento a las caídas.',
        'hi': 'कैमरा चालू है। मैं फिर से गिरने पर नज़र रख रहा हूँ।',
    },
    'camera.already_on': {
        'en': "The camera is already on. I'm checking for falls.",
        'es': 'La cámara ya está encendida. Estoy atento a las caídas.',
        'hi': 'कैमरा पहले से चालू है। मैं गिरने पर नज़र रख रहा हूँ।',
    },
    'camera.not_turned_on': {
        'en': "I couldn't turn the camera on just now. Please ask again in a moment.",
        'es': 'No pude encender la cámara ahora. Pídemelo otra vez en un momento.',
        'hi': 'मैं अभी कैमरा चालू नहीं कर सका। थोड़ी देर में फिर कहिए।',
    },
    # Followed by camera.how.
    'camera.off_cannot_do': {
        'en': "My camera is off, so I can't do that right now.",
        'es': 'Mi cámara está apagada, así que ahora no puedo hacerlo.',
        'hi': 'मेरा कैमरा अभी बंद है, इसलिए मैं यह नहीं कर सकता।',
    },
    'camera.trouble': {
        'en': 'I’m having trouble with my camera. I may miss a fall. I’m trying to reconnect.',
        'es': 'Tengo un problema con la cámara. Puede que no vea una caída. Estoy intentando reconectarla.',
        'hi': 'मेरे कैमरे में दिक्कत आ रही है। हो सकता है कि मैं गिरना न देख पाऊँ। मैं दोबारा जोड़ने की कोशिश कर रहा हूँ।',
    },
    # Followed by try_again.
    'camera.cannot_read': {
        'en': "I couldn't use my camera just now, so I can't read the page.",
        'es': 'Ahora no puedo usar la cámara, así que no puedo leer la página.',
        'hi': 'मैं अभी कैमरा इस्तेमाल नहीं कर पा रहा, इसलिए पत्र नहीं पढ़ सकता।',
    },
    # Followed by try_again.
    'camera.cannot_look': {
        'en': "I couldn't use my camera just now, so I can't look around the room.",
        'es': 'Ahora no puedo usar la cámara, así que no puedo mirar la habitación.',
        'hi': 'मैं अभी कैमरा इस्तेमाल नहीं कर पा रहा, इसलिए कमरा नहीं देख सकता।',
    },
    'try_again': {
        'en': 'Please try again in a minute.',
        'es': 'Inténtalo de nuevo en un minuto.',
        'hi': 'थोड़ी देर में फिर कहिए।',
    },
    'head.not_still': {
        'en': "I couldn't hold my head still just now.",
    },
    # Status and abilities
    'status.working': {
        'en': "Yes, I'm working. I'm listening and the camera is on, so I'm checking for falls.",
        'es': 'Sí, estoy funcionando. Te escucho y la cámara está encendida, así que estoy atento a las caídas.',
        'hi': 'हाँ, मैं काम कर रहा हूँ। मैं सुन रहा हूँ और कैमरा चालू है, इसलिए मैं गिरने पर नज़र रख रहा हूँ।',
    },
    # Followed by camera.how.
    'status.camera_off': {
        'en': "I'm listening, but the camera is off, so I'm not checking for falls.",
        'es': 'Te escucho, pero la cámara está apagada, así que no estoy atento a las caídas.',
        'hi': 'मैं सुन रहा हूँ, पर कैमरा बंद है, इसलिए मैं गिरने पर नज़र नहीं रख रहा।',
    },
    'status.camera_trouble': {
        'en': "I'm listening, but I'm having trouble with my camera. I may miss a fall. I'm trying to reconnect.",
        'es': 'Te escucho, pero tengo un problema con la cámara. Puede que no vea una caída. Estoy intentando reconectarla.',
        'hi': 'मैं सुन रहा हूँ, पर मेरे कैमरे में दिक्कत है। हो सकता है कि मैं गिरना न देख पाऊँ। मैं दोबारा जोड़ने की कोशिश कर रहा हूँ।',
    },
    'status.unknown': {
        'en': "I'm listening. I couldn't check my camera just now.",
        'es': 'Te escucho. Ahora no pude comprobar la cámara.',
        'hi': 'मैं सुन रहा हूँ। मैं अभी कैमरे की स्थिति नहीं जाँच सका।',
    },
    'abilities': {
        'en': "I can talk with you, read a letter you hold up, set reminders and say them on time, look for something in the room, and ask if you're okay if I see a fall. I can't call anyone yet. To pause me, say: Ziggy, go to sleep.",
        'es': 'Puedo conversar contigo, leer una carta que me enseñes, guardar recordatorios y decírtelos a su hora, buscar algo en la habitación y preguntarte si estás bien si veo una caída. Todavía no puedo llamar a nadie. Para pausarme, di: Ziggy, duérmete.',
        'hi': 'मैं आपसे बात कर सकता हूँ, आपका दिखाया हुआ पत्र पढ़ सकता हूँ, रिमाइंडर लगा सकता हूँ और समय पर बता सकता हूँ, कमरे में कोई चीज़ ढूँढ सकता हूँ, और गिरते हुए देखूँ तो पूछ सकता हूँ कि आप ठीक हैं। मैं अभी किसी को फ़ोन नहीं कर सकता। मुझे चुप कराने के लिए कहिए: ज़िगी, सो जाओ।',
    },
    # Help and safety
    'help.unclear': {
        'en': "I didn't catch that. Please tell me again what help you need.",
        'es': 'No te oí bien. Dime de nuevo qué ayuda necesitas.',
        'hi': 'मुझे साफ़ सुनाई नहीं दिया। कृपया फिर से बताइए कि आपको क्या मदद चाहिए।',
    },
    'help.cannot_call': {
        'en': "I heard you. I can't call emergency services.",
        'es': 'Te escuché. No puedo llamar a los servicios de emergencia.',
        'hi': 'मैं आपातकालीन सेवाओं को फोन नहीं कर सकता।',
    },
    'glad': {
        'en': "I'm glad to hear it.",
        'es': 'Me alegro.',
        'hi': 'सुनकर अच्छा लगा।',
    },
    'alert.already_active': {
        'en': 'The simulated alert is already active. No one has been called.',
        'es': 'La alerta de prueba sigue activa. No se ha llamado a nadie.',
        'hi': 'टेस्ट अलर्ट पहले से चालू है। किसी को फ़ोन नहीं किया गया है।',
    },
    'alert.unconfirmed': {
        'en': "I couldn't confirm the test alert. I haven't called anyone.",
        'es': 'No pude confirmar la alerta. No he hecho ninguna llamada.',
        'hi': 'अलर्ट की पुष्टि नहीं हुई। मैंने किसी को फ़ोन नहीं किया है।',
    },
    # Gaps in fall checks
    # Followed by camera.how.
    'gap.camera_off': {
        'en': "The camera is off, so I'm not checking for falls.",
        'es': 'La cámara está apagada, así que no estoy atento a las caídas.',
        'hi': 'कैमरा बंद है, इसलिए मैं गिरने पर नज़र नहीं रख रहा।',
    },
    'gap.view_blocked': {
        'en': "I can't see the room well enough to check for falls. My camera may be covered or facing a wall, or the room may be too dark.",
        'es': 'No veo la habitación lo bastante bien para estar atento a las caídas. Puede que la cámara esté tapada o mirando a una pared, o que haya poca luz.',
        'hi': 'मुझे कमरा इतना साफ़ नहीं दिख रहा कि मैं गिरने पर नज़र रख सकूँ। हो सकता है कैमरा ढका हो, दीवार की तरफ़ हो, या कमरे में बहुत अँधेरा हो।',
    },
    'gap.view_restored': {
        'en': 'I can see the room again.',
        'es': 'Ya vuelvo a ver la habitación.',
        'hi': 'अब मुझे कमरा फिर दिखाई दे रहा है।',
    },
    # Stops and restarts
    # Said by the Mac, not the robot, so it speaks about Ziggy.
    'outage.fault': {
        'en': 'Ziggy is not working right now and is trying to restart. Until Ziggy says it is back, it is not checking for falls or giving reminders.',
        'es': 'Ziggy no está funcionando ahora y está intentando reiniciarse. Hasta que Ziggy diga que ha vuelto, no está atento a las caídas ni da recordatorios.',
        'hi': 'ज़िगी अभी काम नहीं कर रहा है और फिर से चालू होने की कोशिश कर रहा है। जब तक ज़िगी न कहे कि वह वापस आ गया है, वह गिरने पर नज़र नहीं रख रहा और रिमाइंडर नहीं दे रहा।',
    },
    # Said by the Mac.
    'outage.robot': {
        'en': 'Ziggy cannot reach the robot. The robot may be switched off, or its cable may be unplugged. Until Ziggy says it is back, it is not checking for falls or giving reminders.',
        'es': 'Ziggy no puede conectar con el robot. Puede que el robot esté apagado o que su cable esté desconectado. Hasta que Ziggy diga que ha vuelto, no está atento a las caídas ni da recordatorios.',
        'hi': 'ज़िगी रोबोट से जुड़ नहीं पा रहा है। हो सकता है रोबोट बंद हो या उसका तार निकल गया हो। जब तक ज़िगी न कहे कि वह वापस आ गया है, वह गिरने पर नज़र नहीं रख रहा और रिमाइंडर नहीं दे रहा।',
    },
    # Said by the Mac.
    'outage.still': {
        'en': 'Ziggy is still not working. It is not checking for falls or giving reminders. If this goes on, please ask the person who set Ziggy up for help.',
        'es': 'Ziggy sigue sin funcionar. No está atento a las caídas ni da recordatorios. Si esto continúa, pide ayuda a la persona que instaló a Ziggy.',
        'hi': 'ज़िगी अब भी काम नहीं कर रहा है। वह गिरने पर नज़र नहीं रख रहा और रिमाइंडर नहीं दे रहा। अगर ऐसा चलता रहे, तो जिसने ज़िगी को लगाया था उनसे मदद माँगिए।',
    },
    # Said by the robot. {duration} is one of the duration entries.
    'outage.back': {
        'en': 'I am working again. I was off for {duration}. During that time I was not checking for falls or giving reminders.',
        'es': 'Ya estoy funcionando otra vez. Estuve apagado {duration}. Durante ese tiempo no estuve atento a las caídas ni di recordatorios.',
        'hi': 'मैं फिर से काम कर रहा हूँ। मैं {duration} बंद रहा। उस दौरान मैं गिरने पर नज़र नहीं रख रहा था और रिमाइंडर नहीं दे रहा था।',
    },
    'duration.minute': {
        'en': 'about a minute',
        'es': 'alrededor de un minuto',
        'hi': 'लगभग एक मिनट',
    },
    'duration.minutes': {
        'en': 'about {n} minutes',
        'es': 'unos {n} minutos',
        'hi': 'लगभग {n} मिनट',
    },
    'duration.hour': {
        'en': 'about an hour',
        'es': 'alrededor de una hora',
        'hi': 'लगभग एक घंटा',
    },
    'duration.hours': {
        'en': 'about {n} hours',
        'es': 'unas {n} horas',
        'hi': 'लगभग {n} घंटे',
    },
    'duration.day': {
        'en': 'more than a day',
        'es': 'más de un día',
        'hi': 'एक दिन से ज़्यादा',
    },
    # How Ziggy speaks
    'speak.slower': {
        'en': "Okay, I'll speak more slowly.",
        'es': 'De acuerdo, hablaré más despacio.',
        'hi': 'ठीक है, मैं धीरे बोलूँगा।',
    },
    'speak.faster': {
        'en': "Okay, I'll speak faster.",
        'es': 'De acuerdo, hablaré más rápido.',
        'hi': 'ठीक है, मैं थोड़ा तेज़ बोलूँगा।',
    },
    'speak.normal': {
        'en': "Okay, I'm back to my normal speed.",
        'es': 'De acuerdo, vuelvo a mi velocidad normal.',
        'hi': 'ठीक है, मैं फिर सामान्य गति से बोलूँगा।',
    },
    'speak.louder': {
        'en': "Okay, I'm louder now.",
        'es': 'De acuerdo, ahora hablo más alto.',
        'hi': 'ठीक है, अब मेरी आवाज़ तेज़ है।',
    },
    'speak.quieter': {
        'en': "Okay, I'm quieter now.",
        'es': 'De acuerdo, ahora hablo más bajo.',
        'hi': 'ठीक है, अब मेरी आवाज़ धीमी है।',
    },
    'speak.slowest': {
        'en': "This is as slowly as I can speak.",
        'es': 'No puedo hablar más despacio.',
        'hi': 'मैं इससे धीरे नहीं बोल सकता।',
    },
    'speak.fastest': {
        'en': "This is as fast as I can speak.",
        'es': 'No puedo hablar más rápido.',
        'hi': 'मैं इससे तेज़ नहीं बोल सकता।',
    },
    'speak.loudest': {
        'en': "This is as loud as I can go.",
        'es': 'No puedo hablar más alto.',
        'hi': 'मैं इससे ऊँची आवाज़ में नहीं बोल सकता।',
    },
    'speak.quietest': {
        'en': "I won't go any quieter, so that you can still hear me if something is wrong.",
        'es': 'No bajaré más la voz, para que puedas oírme si pasa algo.',
        'hi': 'मैं आवाज़ इससे कम नहीं करूँगा, ताकि कुछ गड़बड़ हो तो आप मुझे सुन सकें।',
    },
    'speak.unchanged': {
        'en': "I couldn't change that just now. Please try again in a moment.",
        'es': 'Ahora no pude cambiarlo. Inténtalo otra vez en un momento.',
        'hi': 'मैं अभी यह नहीं बदल सका। थोड़ी देर में फिर कहिए।',
    },
    # Private reminders. The announcement itself is in vlm/care_profile.py.
    'private.detail': {
        'en': 'Your reminder for {time}: {label}.',
        'es': 'Tu recordatorio de las {time}: {label}.',
        'hi': '{time} का आपका रिमाइंडर: {label}।',
    },
    'private.none': {
        'en': "I don't have a reminder waiting for you.",
        'es': 'No tienes ningún recordatorio pendiente.',
        'hi': 'अभी आपके लिए कोई रिमाइंडर नहीं है।',
    },
    'private.which': {
        'en': 'Which reminder do you mean? Please say its name, like: make the {label} reminder private.',
        'es': '¿Qué recordatorio? Di su nombre, por ejemplo: haz privado el recordatorio {label}.',
        'hi': 'कौन सा रिमाइंडर? उसका नाम बोलिए, जैसे: {label} वाला रिमाइंडर निजी कर दो।',
    },
    'private.no_reminders': {
        'en': "You don't have any reminders yet.",
        'es': 'Todavía no tienes recordatorios.',
        'hi': 'अभी आपका कोई रिमाइंडर नहीं है।',
    },
    'private.already': {
        'en': 'That one is already private.',
        'es': 'Ese ya es privado.',
        'hi': 'वह पहले से निजी है।',
    },
    'private.already_open': {
        'en': 'That one is not private.',
        'es': 'Ese no es privado.',
        'hi': 'वह निजी नहीं है।',
    },
    'private.keep': {
        'en': "Make this reminder private: {row}? I'll only say that you have a reminder, until you ask what it is. Say yes to confirm or no to cancel.",
        'es': '¿Hago privado este recordatorio: {row}? Solo diré que tienes un recordatorio, hasta que me preguntes cuál es. Responde sí o no.',
        'hi': 'क्या यह रिमाइंडर निजी कर दूँ: {row}? जब तक आप न पूछें, मैं सिर्फ़ इतना कहूँगा कि आपका एक रिमाइंडर है। हाँ या नहीं कहिए।',
    },
    'private.open': {
        'en': "Stop keeping this reminder private: {row}? I'll say it out loud when it is due. Say yes to confirm or no to cancel.",
        'es': '¿Dejo de mantener privado este recordatorio: {row}? Lo diré en voz alta cuando llegue la hora. Responde sí o no.',
        'hi': 'क्या यह रिमाइंडर अब निजी न रखूँ: {row}? समय आने पर मैं इसे बोलकर बताऊँगा। हाँ या नहीं कहिए।',
    },
    'private.note': {
        'en': "This one is private, so I'll only say that you have a reminder.",
        'es': 'Este es privado, así que solo diré que tienes un recordatorio.',
        'hi': 'यह निजी है, इसलिए मैं सिर्फ़ इतना कहूँगा कि आपका एक रिमाइंडर है।',
    },
    'repeat.nothing': {
        'en': "I haven't said anything in the last few minutes.",
        'es': 'No he dicho nada en los últimos minutos.',
        'hi': 'मैंने पिछले कुछ मिनटों में कुछ नहीं कहा है।',
    },
    'repeat.check': {
        'en': 'I asked if you are okay. Please tell me if you are okay or if you need help.',
        'es': 'Te pregunté si estás bien. Dime si estás bien o si necesitas ayuda.',
        'hi': 'मैंने पूछा था कि आप ठीक हैं या नहीं। कृपया बताइए कि आप ठीक हैं या आपको मदद चाहिए।',
    },
    # Waiting for a slow answer
    'wait.looking': {
        'en': 'Looking now.',
        'es': 'Estoy mirando.',
        'hi': 'अभी देखता हूँ।',
    },
    'wait.checking': {
        'en': 'Let me check.',
        'es': 'Voy a comprobarlo.',
        'hi': 'मैं पता करता हूँ।',
    },
    'wait.still': {
        'en': "I'm still working on it.",
        'es': 'Sigo en ello.',
        'hi': 'मैं अभी इसी पर काम कर रहा हूँ।',
    },
    # Reading a page
    'page.closer': {
        'en': 'Please bring the page closer to the camera.',
        'es': 'Acerca la página a la cámara.',
        'hi': 'कृपया पन्ना कैमरे के थोड़ा पास लाइए।',
    },
    'page.unclear': {
        'en': "I couldn't see the page clearly enough to take a photo.",
        'es': 'No pude ver bien la página.',
        'hi': 'मुझे पन्ना साफ़ नहीं दिखा। कृपया फिर से दिखाइए।',
    },
    # Limits
    'medication.no_advice': {
        'en': "I can't recommend a medication or dose. Please ask a clinician or pharmacist. If you'd like, you can ask me to read your saved reminders.",
        'es': 'No puedo recomendar un medicamento ni una dosis. Consulta a un médico o farmacéutico. Si quieres, puedes pedirme que lea tus recordatorios guardados.',
        'hi': 'मैं दवा या खुराक की सलाह नहीं दे सकता। कृपया डॉक्टर या फ़ार्मासिस्ट से पूछें। मैं आपके सेव किए हुए रिमाइंडर पढ़ सकता हूँ।',
    },
    'lookups.off': {
        'en': "I can't look that up, because internet lookups are turned off. The person who set me up can turn them on.",
    },
}

# Said in English whatever the language. Each one is a gap to close with a speaker.
ENGLISH_ONLY = frozenset(name for name, texts in TEXT.items() if set(texts) == {'en'})


def code(locale):
    """'hi_IN', 'hi' or None to one of LANGUAGES. Anything unknown is English."""
    short = (locale or 'en')[:2].lower()
    return short if short in LANGUAGES else 'en'


def say(name, locale=None, **fields):
    """The sentence called name, in the language of locale, with any {fields} filled in."""
    texts = TEXT[name]
    text = texts.get(code(locale), texts['en'])
    return text.format(**fields) if fields else text


def review_sheet():
    """Every sentence in every language, for a speaker to check."""
    names = {'en': 'English', 'es': 'Español', 'hi': 'हिन्दी'}
    lines = ['# Fixed sentences Ziggy says', '']
    for name, texts in TEXT.items():
        lines.append(f'## {name}')
        for language in LANGUAGES:
            lines.append(f'- {names[language]}: ' + texts.get(language, '(not written yet, English is used)'))
        lines.append('')
    return '\n'.join(lines)


if __name__ == '__main__':
    print(review_sheet())
