"""Every safety prompt has Spanish and Hindi wording, and natural replies are understood."""
import pytest

import safety
from native_voice.prompts import HINDI, SPANISH, spoken
from safety import Assessment, SafetyController, explicit_reply


def every_prompt(tmp_path):
    """Walk the controller through each path and collect what it asks to be spoken."""
    said=set()
    clock=[1000.0]

    def controller(name):
        c=SafetyController(tmp_path/name,lambda:clock[0])
        c.enable(True)
        return c

    def note(c):
        i=c.snapshot()['incident']
        if i and i['announcement']:
            said.add(i['announcement'])
            c.delivered(i['id'],i['announcement_id'])

    def concern(c,verdict='possible',**fields):
        c.assess(Assessment(verdict=verdict,evidence='Reviewed view',**fields),clock[0]-1,clock[0])
        note(c)

    # Direct check-in, second question, unanswered alert, repeat, late question.
    c=controller('direct.json')
    concern(c)
    for _ in range(2):
        clock[0]+=11
        note(c)
    alert=c.snapshot()['incident']
    assert c.explain_paused_conversation(alert['id'],clock[0])
    note(c)
    clock[0]+=safety.ALERT_REPEATS[0]
    concern(c)
    note(c)
    # Soft check-in, then a visible fall during it.
    c=controller('soft.json')
    concern(c,check_in_level='soft',check_in='Are you comfortable?')
    concern(c,'fall')
    # A spoken request for help.
    c=controller('help.json')
    c.voice_help('I need help')
    note(c)
    # Asked again after an answer, on the floor and elsewhere.
    for place in ('floor','bed'):
        c=controller(place+'.json')
        c.see(clock[0],'down',place)
        concern(c)
        c.respond(c.snapshot()['incident']['id'],'okay',clear_through=clock[0])
        clock[0]+=safety.RECHECKS[0]
        c.see(clock[0],'down',place)
        note(c)
    return said


def test_every_controller_prompt_is_translated(tmp_path):
    said=every_prompt(tmp_path)
    assert {safety.UNANSWERED_ALERT,safety.ALERT_REMINDER,safety.RECHECK,safety.FLOOR_RECHECK,'Are you okay?','Are you comfortable?'}<=said
    assert len(said)>=7
    for text in said:
        assert text in SPANISH, text
        assert text in HINDI, text
        assert spoken(text,'es_ES')==(SPANISH[text],'es_ES')
        assert spoken(text,'hi_IN')==(HINDI[text],'hi_IN')
        assert spoken(text,'en_US')==(text,'en_US')


def test_alerts_keep_saying_that_nobody_was_called():
    for english,table,phrase in (
            (safety.UNANSWERED_ALERT,SPANISH,'ninguna llamada'),(safety.ALERT_REMINDER,SPANISH,'ninguna llamada'),
            (safety.UNANSWERED_ALERT,HINDI,'फ़ोन नहीं'),(safety.ALERT_REMINDER,HINDI,'फ़ोन नहीं')):
        assert phrase in table[english]


@pytest.mark.parametrize('locale,voice',[('es_ES','es_ES'),('hi_IN','hi_IN')])
def test_unknown_question_becomes_the_plain_check_in_in_that_language(locale,voice):
    text,chosen=spoken('I noticed you went down behind the sofa. Are you okay?',locale)
    assert chosen==voice
    assert text==spoken('Are you okay?',locale)[0]
    assert 'okay' not in text.lower()


@pytest.mark.parametrize('locale',['en_US','en','fr_FR','',None])
def test_other_locales_keep_the_english_wording(locale):
    assert spoken('Are you comfortable?',locale)==('Are you comfortable?','en_US')


@pytest.mark.parametrize('words',[
    "I'm okay","I am fine","I'm alright","I'm all right","I'm good","I am well","I'm doing fine",
    "I'm doing okay","I'm feeling good","Yes, I'm alright.","Yeah I'm good now","I'm good, thanks",
    "I'm alright, I'm just resting"])
def test_natural_reassurance_is_accepted(words):
    assert explicit_reply(words)=='okay'


@pytest.mark.parametrize('words',[
    "yes","fine","good","alright","all good","okay","I'm not good","I'm not alright","I am not well",
    "I'm good at this","I'm alright I think","I'm doing badly","she's fine","he is okay",
    "I think I'm okay","am I okay","I'm good but my leg hurts"])
def test_vague_or_third_person_replies_are_not_an_all_clear(words):
    assert explicit_reply(words)!='okay'


@pytest.mark.parametrize('words',["I'm alright but I need help","I'm good and I'm hurt","I am fine but please help me"])
def test_reassurance_with_a_request_is_still_a_request(words):
    assert explicit_reply(words)=='help'
