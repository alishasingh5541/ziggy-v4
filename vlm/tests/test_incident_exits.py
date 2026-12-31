"""An incident that nobody answers must repeat, then let go. It must never latch."""
import pytest

import safety
from safety import Assessment, SafetyController


@pytest.fixture
def system(tmp_path):
    clock=[1000.0]
    controller=SafetyController(tmp_path/'incidents.json',lambda:clock[0])
    controller.enable(True)
    return controller,clock


def review(c,verdict='no_event',**fields):
    return c.assess(Assessment(verdict=verdict,evidence='Reviewed view',**fields),c.clock()-1,c.clock())['incident']


def delivered(c):
    i=c.snapshot()['incident']
    return c.delivered(i['id'],i['announcement_id'])['incident']


def unanswered_alert(c,t):
    """A direct check-in that is asked twice, never answered, and announced."""
    review(c,'possible')
    for _ in range(2):
        delivered(c)
        t[0]+=11
    alert=c.snapshot()['incident']
    assert alert['state']=='alert' and alert['announcement']==safety.UNANSWERED_ALERT
    return delivered(c)


def test_open_alert_is_repeated_on_a_backoff(system):
    c,t=system
    first=unanswered_alert(c,t)
    assert first['announcement'] is None
    gaps=[]
    for _ in range(len(safety.ALERT_REPEATS)+2):
        waited=0
        while c.snapshot()['incident']['announcement'] is None:
            t[0]+=1
            waited+=1
            review(c,'possible')  # the person is still down, so the alert stays open
        repeat=c.snapshot()['incident']
        assert repeat['state']=='alert' and repeat['announcement']==safety.ALERT_REMINDER
        assert not repeat['awaiting_response'] and repeat['deadline'] is None
        gaps.append(waited)
        delivered(c)
    assert gaps==[*safety.ALERT_REPEATS,safety.ALERT_REPEATS[-1],safety.ALERT_REPEATS[-1]]


def test_alert_that_was_never_played_is_offered_again(system):
    c,t=system
    review(c,'possible')
    for _ in range(2):
        delivered(c)
        t[0]+=11
    first=c.snapshot()['incident']
    t[0]+=safety.PROMPT_RETRY-1
    assert c.snapshot()['incident']['announcement_id']==first['announcement_id']
    t[0]+=1
    again=c.snapshot()['incident']
    assert again['announcement']==safety.UNANSWERED_ALERT
    assert again['announcement_id']!=first['announcement_id']
    assert again['state']=='alert'


def test_unanswered_alert_stands_down_after_ordinary_views_without_an_all_clear(system):
    c,t=system
    old=unanswered_alert(c,t)
    review(c)
    t[0]+=safety.ALERT_QUIET-1
    review(c)
    assert c.snapshot()['incident']['id']==old['id']
    t[0]+=1
    assert c.snapshot()['incident'] is None
    assert c.events[-1]['event']=='stood_down' and c.events[-1]['cause']=='ordinary_views'
    assert c.cleared_through is None and c.cooldown==0
    # Nothing was acknowledged, so the next concern is asked about again.
    fresh=review(c,'possible')
    assert fresh['state']=='checking' and fresh['id']!=old['id'] and fresh['attempt']==1


@pytest.mark.parametrize('verdict',['possible','fall','unknown'])
def test_a_concern_or_an_unreadable_view_restarts_the_count(system,verdict):
    c,t=system
    old=unanswered_alert(c,t)
    review(c)
    t[0]+=safety.ALERT_QUIET-5
    review(c,verdict)
    t[0]+=10
    review(c)
    assert c.snapshot()['incident']['id']==old['id']
    t[0]+=safety.ALERT_QUIET-1
    assert c.snapshot()['incident']['id']==old['id']
    t[0]+=1
    assert c.snapshot()['incident'] is None


def test_alert_stays_open_while_the_person_is_still_down(system):
    c,t=system
    old=unanswered_alert(c,t)
    for _ in range(3*safety.UNSEEN_LIMIT//30):
        t[0]+=30
        review(c,'possible')
        current=c.snapshot()['incident']
        assert current['id']==old['id'] and current['state']=='alert'
        if current['announcement']:
            delivered(c)


def test_unanswered_soft_check_in_stands_down_sooner_and_never_alerts(system):
    c,t=system
    review(c,'possible',check_in_level='soft',check_in='Are you comfortable?')
    for _ in range(2):
        delivered(c)
        t[0]+=11
    parked=c.snapshot()['incident']
    assert parked['state']=='checking' and not parked['awaiting_response'] and parked['announcement'] is None
    review(c)
    t[0]+=safety.SOFT_QUIET-1
    assert c.snapshot()['incident']['id']==parked['id']
    t[0]+=1
    assert c.snapshot()['incident'] is None
    assert not any(e.get('state')=='alert' for e in c.events)


def test_alert_with_no_usable_review_stands_down_after_the_limit(system):
    c,t=system
    old=c.voice_help('I need help')['incident']
    assert old['state']=='alert'
    delivered(c)
    c.enable(False)  # video off, so no review can show an ordinary room
    elapsed=0
    while elapsed<safety.UNSEEN_LIMIT-1:
        step=min(30,safety.UNSEEN_LIMIT-1-elapsed)
        t[0]+=step
        elapsed+=step
        current=c.snapshot()['incident']
        assert current['id']==old['id']
        if current['announcement']:
            delivered(c)
    t[0]+=1
    assert c.snapshot()['incident'] is None
    assert c.events[-1]['event']=='stood_down' and c.events[-1]['cause']=='no_review'


def test_reply_still_clears_an_alert_between_repeats(system):
    c,t=system
    old=unanswered_alert(c,t)
    t[0]+=safety.ALERT_REPEATS[0]
    assert c.snapshot()['incident']['announcement']==safety.ALERT_REMINDER
    delivered(c)
    t[0]+=5
    assert c.spoken_verdict(old['id'],'okay',"I'm okay",captured_at=t[0]-1,ended_at=t[0]) is not None
    assert c.snapshot()['incident']['state']=='resolved'


def test_reply_window_and_escalation_are_unchanged(system):
    c,t=system
    i=review(c,'possible')
    review(c)  # an ordinary view during the question must not shorten it
    delivered(c)
    t[0]+=9
    assert c.snapshot()['incident']['attempt']==1
    t[0]+=2
    assert c.snapshot()['incident']['attempt']==2
    delivered(c)
    t[0]+=11
    alert=c.snapshot()['incident']
    assert alert['id']==i['id'] and alert['state']=='alert'
