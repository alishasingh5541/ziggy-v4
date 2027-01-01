"""One "I'm okay" closes a question, not the matter. A person still down is asked again.

A fake clock and written observations. No camera, model, robot or speaker.
"""
import pytest

import safety
from rest_continuity import down_or_up
from safety import FLOOR_RECHECK, RECHECK, RECHECKS
from test_rest_and_writing import bed, floor, review, room  # noqa: F401 (room is a fixture)


def standing(**changes):
    return floor(**{**dict(action='monitor',person_down=False,kind='other',new_event=False,
                           observation='One person is standing near the bed.'),**changes})


def seated_low(**changes):
    return standing(**{**dict(observation='One person is seated on the floor.',relation='same'),**changes})


def deliver(c):
    i=c.snapshot()['incident']
    c.delivered(i['id'],i['announcement_id'])
    return i


def okay(c):
    i=c.snapshot()['incident']
    assert c.spoken_verdict(i['id'],'okay',"I'm okay.",captured_at=c.clock(),ended_at=c.clock())
    return i['id']


def ask(c,observation=None):
    first=review(c,observation or floor())
    assert first['state']=='checking' and 'recheck' not in first
    deliver(c)
    return okay(c)


def until_asked(c,advance,observation,limit,every=5):
    """Seconds until a new check-in opens while the same view is reviewed."""
    old=c.snapshot()['incident']
    waited=0
    while waited<limit:
        advance(every)
        waited+=every
        c.see(c.clock(),*down_or_up(observation))
        i=c.snapshot()['incident']
        if i and i['state']=='checking' and (not old or i['id']!=old['id']):
            return waited
    return None


def test_agreed_timings():
    assert RECHECKS==(60,600,1200)


def test_someone_still_on_the_floor_is_asked_after_a_minute_then_ten_then_every_twenty(room):
    c,advance=room
    ask(c)
    for expected in (60,600,1200,1200,1200):
        assert until_asked(c,advance,floor(),2000)==expected
        i=deliver(c)
        assert i['announcement']==FLOOR_RECHECK
        assert (i['state'],i['attempt'],i['check_in_level'],i['awaiting_response'])==('checking',1,'direct',True)
        okay(c)


def test_a_recheck_nobody_answers_becomes_the_same_test_alert(room):
    c,advance=room
    ask(c)
    until_asked(c,advance,floor(),100)
    for _ in range(2):
        deliver(c)
        advance(11)
    alert=c.snapshot()['incident']
    assert alert['state']=='alert' and alert['announcement']==safety.UNANSWERED_ALERT


def test_getting_up_ends_it(room):
    c,advance=room
    ask(c)
    assert until_asked(c,advance,standing(),30) is None
    assert c.watch is None
    assert until_asked(c,advance,floor(),1500) is None  # a new fall is the ordinary path's job


def test_one_upright_view_is_not_enough(room):
    """A visitor can be the only person in one caption."""
    c,advance=room
    ask(c)
    advance(5)
    c.see(c.clock(),'up',None)
    assert until_asked(c,advance,floor(),100)==55


def test_sitting_up_on_the_floor_is_still_on_the_floor(room):
    c,advance=room
    ask(c)
    assert until_asked(c,advance,seated_low(),100)==60
    assert c.snapshot()['incident']['announcement']==FLOOR_RECHECK


def test_someone_still_lying_in_bed_is_asked_once_more_and_then_left_alone(room):
    c,advance=room
    ask(c,bed())
    assert until_asked(c,advance,bed(),100)==60
    assert c.snapshot()['incident']['announcement']==RECHECK
    deliver(c)
    okay(c)
    assert until_asked(c,advance,bed(),3000) is None


def test_moving_from_the_floor_to_a_bed_or_chair_ends_it(room):
    c,advance=room
    for place in (bed(),standing(observation='One person is seated on a chair.')):
        ask(c,floor(loss_of_support=True))
        assert until_asked(c,advance,place,1500) is None


def test_nobody_in_view_is_not_asked_and_is_let_go(room):
    c,advance=room
    ask(c)
    empty=standing(observation='No person is visible in the empty room.')
    assert down_or_up(empty)==(None,None)
    assert until_asked(c,advance,empty,safety.WATCH_UNSEEN+10) is None
    assert c.watch is None


def test_a_question_that_came_due_out_of_view_is_asked_when_the_person_is_seen_again(room):
    c,advance=room
    ask(c)
    assert until_asked(c,advance,standing(action='view_uncertain'),200) is None
    assert until_asked(c,advance,floor(),100)==5


def test_turning_the_camera_off_ends_it(room):
    c,advance=room
    ask(c)
    c.enable(False)
    c.enable(True)
    assert until_asked(c,advance,floor(),1500) is None


def test_a_test_incident_never_starts_or_ends_a_watch(room):
    from safety import Assessment
    c,advance=room
    def simulate():
        c.assess(Assessment(verdict='possible',new_event=True,evidence='Test'),c.clock(),c.clock(),simulated=True)
        deliver(c)
        okay(c)
    simulate()
    assert c.watch is None
    advance(5)
    ask(c)
    before=dict(c.watch)
    advance()
    simulate()
    assert c.watch==before


def test_closing_it_on_the_dashboard_skips_only_the_early_question(room):
    c,advance=room
    first=review(c,floor())
    c.acknowledge(first['id'])
    assert until_asked(c,advance,floor(),2000)==600


def test_an_alert_that_stands_down_with_the_person_on_the_floor_is_not_the_end(room):
    c,advance=room
    review(c,floor())
    for _ in range(2):
        deliver(c)
        advance(11)
    deliver(c)
    waited=0
    while c.snapshot()['incident']:
        advance(5)
        waited+=5
        review(c,seated_low(relation='unknown'))
        if (c.snapshot()['incident'] or {}).get('announcement'):
            deliver(c)
        assert waited<900
    assert c.events[-1]['event']=='stood_down'
    assert until_asked(c,advance,seated_low(),700)==600


def test_an_answer_to_a_recheck_is_not_followed_at_once_by_another_check(room):
    """Through the real review path: the same person, in the same picture."""
    c,advance=room
    ask(c)
    asked=0
    for _ in range(200):
        advance(3)
        i=review(c,floor(relation='same',new_event=False),seconds=1)
        if i['state']=='checking':
            asked+=1
            assert i['recheck']==asked
            deliver(c)
            okay(c)
    assert asked==1  # ten minutes of reviews hold the one-minute question only


@pytest.mark.parametrize('text,down,expected',[
    ('One person lies on the floor while another person stands beside them.',None,('down','floor')),
    ('One person lies on the floor while another person stands beside them.',True,('down','floor')),
    # Contradictory. Neither down nor up may be concluded.
    ('One person lies on the floor while another person stands beside them.',False,(None,None)),
    ('One person rises from the floor to standing.',False,('up',None)),
    ('Person is slumped in a chair.',False,('down','seat')),
    ('One person is seated on a chair.',False,('up','seat')),
    ('One person is lying in bed.',False,('down','bed')),
    ('The person is seated.',False,(None,None)),
])
def test_what_counts_as_down(text,down,expected):
    assert down_or_up(floor(action='monitor',person_down=down,observation=text))==expected


@pytest.mark.parametrize('posture,surface,down,expected',[
    ('sitting','floor',False,('down','floor')),
    ('kneeling','floor',False,('down','floor')),
    ('lying','floor',True,('down','floor')),
    ('lying','bed',False,('down','bed')),
    ('slumped','seat',False,('down','seat')),
    ('lying','unclear',None,('down',None)),
    ('sitting','seat',False,('up','seat')),
    ('standing','none',False,('up',None)),
    ('nobody','none',False,(None,None)),
    ('unclear','floor',False,(None,None)),
    ('sitting','unclear',False,(None,None)),
    ('lying','floor',False,(None,None)),  # it contradicts itself
])
def test_the_vision_model_says_where_the_person_is(posture,surface,down,expected):
    """Whatever words its sentence uses."""
    said=floor(action='monitor',person_down=down,posture=posture,surface=surface,
               observation='Person is propped against the wall, legs out, on the tiles.')
    assert down_or_up(said)==expected


def test_a_clear_down_answer_wins_over_the_reported_position():
    assert down_or_up(floor(person_down=True,posture='standing',surface='none'))==('down','floor')
    assert down_or_up(standing(action='view_uncertain',posture='standing',surface='none'))==(None,None)


def test_someone_propped_against_a_wall_is_asked_again(room):
    c,advance=room
    ask(c)
    propped=standing(posture='sitting',surface='floor',
                     observation='Person is propped against the wall, legs out, on the tiles.')
    assert until_asked(c,advance,propped,100)==60


def test_an_odd_or_missing_position_never_costs_the_fall_decision():
    import cosmos_safety
    base='"person_down":true,"loss_of_support":true,"observation":"A person fell.","kind":"fall","action":"check_in","relation":"unknown","new_event":true'
    for extra in ('',',"posture":"sprawled","surface":7',',"posture":"Lying","surface":"floor"'):
        said=cosmos_safety.parse('{'+base+extra+'}')
        assert said.action=='check_in' and down_or_up(said)==('down','floor')
    assert (said.posture,said.surface)==('lying','floor')
