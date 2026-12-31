"""Separate reading an existing schedule from making a treatment decision.

This module never sees the profile or the name of a saved medication.
Gemma handles ambiguous language. Only explicit schedule requests can open it.
"""
import re

SCHEDULE = re.compile(
    r"\b(?:reminders?|alarms?|reminded|remind me|my (?:daily |medication )?schedule|scheduled (?:today|next|for me)|recordatorios?|alarmas?|recordarme|"
    r"programad[oa]s?|horarios?)\b|रिम[ािइईैँंॉए]+[डदण]र|अनुस्मारक", re.I)
MEDICINE = re.compile(
    r"\b(?:medications?|medicines?|meds?|pills?|tablets?|capsules?|prescriptions?|doses?|dosages?|"
    r"painkillers?|pain relievers?|medicamentos?|medicinas?|pastillas?|recetas?|dosis|fármacos?)\b"
    r"|दवा|गोली|खुराक", re.I)
DECISION = re.compile(
    r"\b(?:dosages?|doses?|dosis|how (?:much|many|often)|recommend\w*|prescrib\w*|"
    r"safe|interact(?:ions?|s)?|side effects?|mix|"
    r"(?:can|could|may|should|shall|do|would) (?:i|we|he|she|they) (?:still |also )?"
    r"(?:take|give|combine|start|stop taking|use|try|switch|increase|decrease)|"
    r"recomiend\w*|mezclar|combinar|tomar ahora)\b"
    r"|खुराक|क्या लूँ|ले सकत", re.I)
# These words are a treatment question only next to a medicine. On their own
# they are ordinary scheduling: "set another reminder", "can I add a reminder".
WITH_MEDICINE = re.compile(
    r"\b(?:double|skip|instead|early|another|puedo|debo|deber[ií]a|podr[ií]a)\b", re.I)
# A Spanish "can I / should I" with no medicine named is still a treatment
# question when it is about taking or combining something.
TREATMENT_VERB = re.compile(
    r"\b(?:puedo|debo|deber[ií]a|podr[ií]a)\b.*\b(?:tomar\w*|mezclar\w*|combinar\w*|usar\w*|"
    r"dejar de|aumentar\w*|reducir\w*|saltar\w*)", re.I)
# Asking where a physical thing is, with no question about taking it.
LOCATE = re.compile(
    r"\b(?:find|look for|locate|buscar|read|label|letter|bottle|leer|etiqueta|"
    r"where (?:is|are|did i (?:put|leave|keep))|have you seen|(?:lost|misplaced|dropped) my|"
    r"d[oó]nde (?:est[aá]n?|dej[eé]|puse))\b|कहाँ|कहां", re.I)
SYMPTOM = re.compile(
    r"\b(?:headaches?|fever|migraine|pain|hurts?|hurting|ache|aching|sore|sick|symptoms?|"
    r"dolor|duele|fiebre|migraña|síntomas?)\b|दर्द|बुखार", re.I)
# Catch direct decisions even with no medication name ("Should I take it now?").
TAKE = re.compile(
    r"\b(?:what|which) (?:can|could|may|should|do) (?:i|we) take(?:$| for| if)|"
    r"\b(?:can|could|should|may) (?:i|we|he|she|they) (?:also |still )?take "
    r"(?:it\b|them\b|one\b|another\b|some\b|\d+|\w+(?: now| today| tonight)?$)|"
    r"\b(?:is it safe to|how much|how many|how often)\b.*\btake\b|"
    r"\b(?:puedo|debo|debería) tomar (?:otra|otro|\d+|\w+$)|"
    r"\b(?:qué|que) (?:puedo|debo) tomar\b", re.I)
SPANISH = re.compile(r"[¿¡]|\b(?:medicamentos?|medicinas?|pastillas?|dosis|recordatorios?|"
                     r"tomar\w*|duele|dolor|puedo|debo|cuánto|qué)\b", re.I)


def boundary(question):
    if re.search('[\u0900-\u097f]', question):
        return "मैं दवा या खुराक की सलाह नहीं दे सकता। कृपया डॉक्टर या फ़ार्मासिस्ट से पूछें। मैं आपके सेव किए हुए रिमाइंडर पढ़ सकता हूँ।"
    if SPANISH.search(question):
        return ("No puedo recomendar un medicamento ni una dosis. Consulta a un médico o farmacéutico. "
                "Si quieres, puedes pedirme que lea tus recordatorios guardados.")
    return ("I can't recommend a medication or dose. Please ask a clinician or pharmacist. "
            "If you'd like, you can ask me to read your saved reminders.")


def guard(question):
    q = ' '.join(question.casefold().split()).strip(' .!?¿¡')
    medication = MEDICINE.search(q)
    schedule = SCHEDULE.search(q)
    # Advice wins even when a saved reminder is mentioned in the same request.
    if TAKE.search(q) or (SYMPTOM.search(q) and
            (medication or schedule or re.search(r'\b(take|relief|treat|try|tomar|aliviar)\b',q))):
        return boundary(q)
    if (medication or schedule) and (DECISION.search(q) or TREATMENT_VERB.search(q)) and not (
            schedule and re.search(r'\bhow many (?:medication )?reminders\b',q)):
        return boundary(q)
    if medication and WITH_MEDICINE.search(q):
        return boundary(q)
    if medication and not schedule:
        # Reading print and locating a physical object may mention medicine.
        if LOCATE.search(q):
            return None
        return boundary(q)
    return None
