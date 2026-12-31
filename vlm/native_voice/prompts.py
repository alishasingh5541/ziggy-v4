"""Deterministic local speech for an active incident. No model or network call."""
from safety import ALERT_REMINDER, FLOOR_RECHECK, RECHECK, UNANSWERED_ALERT

SPANISH = {
    "Are you okay?": "¿Estás bien?",
    "Are you comfortable?": "¿Te sientes bien?",
    "Are you okay? Do you need help?": "¿Estás bien? ¿Necesitas ayuda?",
    "I heard you. Before we continue, please tell me if you are okay or need help.":
        "Te escuché. Antes de continuar, dime si estás bien o necesitas ayuda.",
    "Local test alert. A safety hazard needs attention. Are you okay? No one has been contacted.":
        "Alerta de prueba. Hay un posible peligro. ¿Estás bien? No se ha contactado a nadie.",
    "Test alert: simulating an emergency call because you requested help. No call is being placed.":
        "Alerta de prueba. Pediste ayuda. Esto es una simulación. No se está haciendo ninguna llamada.",
    UNANSWERED_ALERT:
        "Alerta de prueba. No pude confirmar que estés bien. No se está haciendo ninguna llamada. Dime si estás bien o necesitas ayuda.",
    ALERT_REMINDER:
        "La alerta de prueba sigue abierta. No se ha hecho ninguna llamada. Dime si estás bien o necesitas ayuda.",
    RECHECK: "Solo quiero comprobarlo otra vez. ¿Estás bien?",
    FLOOR_RECHECK: "Parece que sigues en el suelo. ¿Estás bien?",
}

# The replies these invite, "मैं ठीक हूँ" and "मुझे मदद चाहिए", are the ones the
# reply parser accepts. Keep the wording aligned with it.
HINDI = {
    "Are you okay?": "क्या आप ठीक हैं?",
    "Are you comfortable?": "क्या आप आराम से हैं?",
    "Are you okay? Do you need help?": "क्या आप ठीक हैं? क्या आपको मदद चाहिए?",
    "I heard you. Before we continue, please tell me if you are okay or need help.":
        "मैंने आपकी बात सुनी। आगे बढ़ने से पहले कृपया बताइए कि आप ठीक हैं या आपको मदद चाहिए।",
    "Local test alert. A safety hazard needs attention. Are you okay? No one has been contacted.":
        "टेस्ट अलर्ट। यहाँ कोई ख़तरा हो सकता है। क्या आप ठीक हैं? किसी से संपर्क नहीं किया गया है।",
    "Test alert: simulating an emergency call because you requested help. No call is being placed.":
        "टेस्ट अलर्ट। आपने मदद माँगी है। यह केवल अभ्यास है। किसी को फ़ोन नहीं किया जा रहा है।",
    UNANSWERED_ALERT:
        "टेस्ट अलर्ट। मैं पक्का नहीं कर सका कि आप ठीक हैं। किसी को फ़ोन नहीं किया जा रहा है। कृपया बताइए कि आप ठीक हैं या आपको मदद चाहिए।",
    ALERT_REMINDER:
        "टेस्ट अलर्ट अभी भी चालू है। किसी को फ़ोन नहीं किया गया है। कृपया बताइए कि आप ठीक हैं या आपको मदद चाहिए।",
    RECHECK: "मैं बस एक बार फिर पूछ रहा हूँ। क्या आप ठीक हैं?",
    FLOOR_RECHECK: "लगता है आप अभी भी फ़र्श पर हैं। क्या आप ठीक हैं?",
}
TABLES = {"es": (SPANISH, "es_ES"), "hi": (HINDI, "hi_IN")}


def check_in(text, locale):
    if locale.startswith("es") and text in SPANISH:
        return SPANISH[text], "es_ES"
    return text, "en_US"


def spoken(text, locale):
    """Return a safety prompt and its voice in the person's saved language.

    A question the table does not know is replaced by the plain check-in in
    that language. English words are never handed to a Spanish or Hindi voice.
    """
    table, voice = TABLES.get((locale or "")[:2], (None, "en_US"))
    if table is None:
        return text, voice
    return table.get(text, table["Are you okay?"]), voice
