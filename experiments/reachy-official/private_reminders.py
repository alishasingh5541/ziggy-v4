"""Private reminders: "you have a reminder" aloud, the detail only when asked.

A reminder about health or money can come due while someone is visiting. When
it is marked private, the announcement never holds its name. This file has the
words people use to mark one and to ask for one. The observer keeps the record.
"""
import re

from speaking import _folded
import voice_commands as voice

_WHAT = {
    'en': r"(?:what(?:'s| is| was| are| were)|tell me|read(?: me)?|give me|let me hear) (?:my|the|that|this) (?:private |last |latest )*reminder(?: about| for| say(?:ing)?)?|"
          r"what (?:does|did) (?:my|the|that) (?:private )?reminder say|which reminder(?: is it| was it| was that)?|what reminder(?: is it| was it| was that)?|"
          r"what(?:'s| is| was) (?:my|the|that) (?:private )?reminder about",
    'es': r"(?:cuál|qué) (?:es|era) (?:mi|el|ese) recordatorio(?: privado)?|(?:dime|léeme) (?:mi|el|ese) recordatorio(?: privado)?|"
          r"qué recordatorio(?: es| era)?|de qué es (?:mi|el) recordatorio",
    'hi': r"(?:मेरा |वह |वो |यह |ये )?(?:निजी |प्राइवेट )?रिमाइंडर (?:क्या (?:है|था)|बताओ|बताइए|सुनाओ|सुनाइए|पढ़ो|पढ़िए)|"
          r"कौन सा रिमाइंडर(?: है| था)?",
}
# Only sensible just after Ziggy said there is one. Otherwise ordinary talk.
_WHAT_IS_IT = {
    'en': r"what(?:'s| is| was) (?:it|that)(?: about| for)?|tell me(?: what it is| what it was)?",
    'es': r"(?:qué|cuál) (?:es|era)|de qué es|dime(?: qué es| cuál es)?",
    'hi': r"(?:वह |वो |यह |ये )?क्या (?:है|था)|बताओ|बताइए",
}
_ASKED = [(language, _folded(words)) for language, words in _WHAT.items()]
_ASKED_SOON = [(language, _folded(words)) for language, words in _WHAT_IS_IT.items()]


def asked(text):
    """(language, vague, named) if this asks what the reminder is, or None."""
    if not text or len(text) > 120:
        return None
    value, named = voice._request(text)
    for vague, table in ((False, _ASKED), (True, _ASKED_SOON)):
        for language, words in table:
            if value and words.fullmatch(value):
                return language, vague, named
    return None


# Marking one. Only wording about the reminder itself counts, so "remind me
# about the private dinner" stays an ordinary reminder.
_OPEN = re.compile(
    r"\b(?:not|isn't|no longer|never|don't (?:make|keep)|stop (?:making|keeping))\b.{0,40}\b(?:private(?:ly)?|secret)\b|"
    r"\b(?:make|set|mark|turn|keep)\b.{0,70}\breminders?\b.{0,40}\b(?:public|un-?private)\b|"
    r"\b(?:no|deja de)\b.{0,40}\b(?:privad[oa]s?|en privado)\b|"
    r"(?:निजी|प्राइवेट) (?:नहीं|मत)", re.I)
_PRIVATE = re.compile(
    r"\bprivate(?= (?:\w+ ){0,2}reminders?\b)|\bprivately\b|\bin private\b|"
    r"(?:,? ?\b(?:and|but) )?\b(?:please )?(?:make|keep|mark|set) (?:it|this|that|this one|that one)(?: as)? (?:private|secret)\b|"
    r"\bas (?:a )?private\b(?= *(?:$|[.,!?]))|"
    r"(?:,? ?\by )?\b(?:hazlo|que sea|ponlo) privado\b|\b(?:en privado|de forma privada)\b|(?<=recordatorio )privado\b|"
    r"(?:निजी|प्राइवेट)(?= रिम)|(?:और )?इसे (?:निजी|प्राइवेट) (?:रखो|रखना|रखिए|बनाओ|कर दो)|निजी तौर पर", re.I)
_TOGGLE = re.compile(
    r"\b(?:make|keep|mark|set|turn|change)\b.{0,90}\breminders?\b.{0,40}\b(?:private|secret|public)\b|"
    r"\breminders?\b.{0,30}\b(?:should|must|to) (?:not |no longer )?be (?:private|secret|public)\b|"
    r"\b(?:pon|haz|marca|cambia)\b.{0,90}\brecordatorio\b.{0,40}\bprivado\b|"
    r"\b(?:pon|haz|marca)(?: como)? privado (?:el|mi) recordatorio\b|"
    r"रिम.{0,60}(?:निजी|प्राइवेट) (?:नहीं |मत )?(?:करो|कर दो|कीजिए|बनाओ|रखो|रखिए)", re.I)
_IT = re.compile(
    r"(?:(?:yes|and|but|also|no) )?(?:please )?(?:make|keep|mark|set) (?:it|this|that|this one|that one)(?: as)? (not )?private|"
    r"(?:hazlo|que sea|ponlo) privado|इसे (?:निजी|प्राइवेट) (?:रखो|रखना|रखिए|बनाओ|कर दो)")
_FILLER = set("""ziggy please can could you would i i'd like want to make keep mark set turn change my the a an that this one
    reminder reminders for about at on as be should must private secret public not no longer it is anymore any more and
    pon haz marca cambia mi el la los las un una recordatorio de del para por favor como privado sea que
    मेरा मेरे मेरी वाला वाले वाली को का की के निजी प्राइवेट नहीं मत करो कर दो कीजिए बनाओ रखो रखिए रिमाइंडर""".split())


def wording(text):
    """(text without the words about privacy, True or None).

    The model that reads the reminder never sees these words, so it cannot
    put them in the reminder's name.
    """
    if _OPEN.search(text):
        return text, None
    found = _PRIVATE.search(text)
    if not found:
        return text, None
    rest = re.sub(r'\s+([.,!?])', r'\1', ' '.join(_PRIVATE.sub(' ', text).split()))
    return re.sub(r',\s*([.!?]|$)', r'\1', rest), True


def about_pending(text):
    """True, False or None: "make it private" said about the reminder just read back."""
    match = _IT.fullmatch(voice.addressed(text))
    return None if not match else not match[1]


def toggle(text):
    """True or False for a request to change only the privacy of a saved reminder."""
    if not _TOGGLE.search(text) or re.search(r'["“”«»]', text):
        return None
    opening = _OPEN.search(text)
    if not opening and _NEW.search(text):
        return None
    return not (opening or re.search(r'\bpublic\b', text, re.I))


# "Set a private reminder to call the bank" adds one. It is not a change.
_NEW = re.compile(r"\b(?:private|secret) (?:\w+ )?reminders?\b.{0,6}\b(?:to|for|about|at)\b|"
                  r"\b(?:new|an?|another) (?:\w+ )?reminder\b|\b(?:un|nuevo|otro) recordatorio\b|(?:नया|एक) (?:\S+ )?रिम|"
                  r"\b(?:make|keep|mark|set) (?:it|this|that) (?:private|secret)\b", re.I)


def matching(text, rows):
    """The saved reminders this could mean, by the name or the clock time."""
    said = voice.plain(text)
    times = set()
    for hour, minute, half in re.findall(r'\b(\d{1,2})(?::(\d\d))?\s*([ap])\.?\s*m\b', text, re.I):
        if 1 <= int(hour) <= 12:
            times.add(f"{int(hour) % 12+(12 if half.lower() == 'p' else 0):02}:{minute or '00'}")
    words = {re.sub(r"'s$", '', w) for w in said.split()}-_FILLER
    words = {w for w in words if not re.fullmatch(r'\d+|[ap]m?|\d+[ap]m|m', w)}
    found = [i for i, row in enumerate(rows)
             if (not times or row['at'] in times) and words <= set(voice.plain(row['label']).split())]
    return found
