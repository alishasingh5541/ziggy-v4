"""A reminder counts as said only after its words were played.

The caller that speaks reminders asks with track=True and reports back with
mark_spoken. These tests move a fake clock. No robot, speech or model.
"""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from care_profile import CareStore, LATE_WINDOW, RETRY_EVERY

ZONE=ZoneInfo('America/Los_Angeles')
SAVED=datetime(2026,12,10,9,0,0,tzinfo=ZONE).timestamp()     # when the profile was saved
DUE=datetime(2026,12,10,18,30,0,tzinfo=ZONE).timestamp()     # the evening reminder
PLANTS={'name':'Asha','reminders':[{'at':'18:30','label':'Water the plants'}]}
KEY='2026-12-10|18:30|water the plants'


class Clock:
    def __init__(self,now):
        self.now=now

    def __call__(self):
        return self.now


def store(tmp_path,clock,profile=PLANTS):
    care=CareStore(tmp_path/'care-profile.json',clock=clock)
    if profile:
        care.save(profile)
    return care


def running(tmp_path,profile=PLANTS):
    """A store that has been polling since the morning, as the observer does."""
    clock=Clock(SAVED)
    care=store(tmp_path,clock,profile)
    assert care.due(track=True)==[]
    return care,clock


def test_an_occurrence_stays_due_until_its_words_were_played(tmp_path):
    care,clock=running(tmp_path)
    clock.now=DUE+3
    rows=care.due(track=True)
    assert [r['id'] for r in rows]==[KEY]
    assert rows[0]['text']=='Asha, this is your reminder: Water the plants.' and not rows[0]['late']
    assert care.deliveries[KEY]['state']=='due'
    assert json.loads(care.path.read_text())['deliveries'][KEY]['state']=='due'
    care.mark_spoken(KEY)
    assert care.deliveries[KEY]['state']=='shown'
    assert json.loads(care.path.read_text())['deliveries'][KEY]['state']=='shown'
    clock.now=DUE+600
    assert care.due(track=True)==[]


def test_an_unplayed_reminder_is_offered_again_each_minute(tmp_path):
    care,clock=running(tmp_path)
    clock.now=DUE+3
    assert len(care.due(track=True))==1
    clock.now=DUE+3+RETRY_EVERY-5
    assert care.due(track=True)==[]
    clock.now=DUE+3+RETRY_EVERY
    again=care.due(track=True)
    assert [r['id'] for r in again]==[KEY] and not again[0]['late']
    clock.now+=5
    assert care.due(track=True)==[]
    clock.now=DUE+200
    late=care.due(track=True)
    assert late[0]['late'] and late[0]['text']=='Asha, this reminder was due at 6:30 PM: Water the plants.'
    care.mark_spoken(KEY)
    clock.now=DUE+900
    assert care.due(track=True)==[]


def test_a_restart_before_playback_offers_it_again(tmp_path):
    care,clock=running(tmp_path)
    clock.now=DUE+3
    assert len(care.due(track=True))==1
    # The app stops before anything is played and starts again 90 seconds later.
    clock.now=DUE+93
    restarted=CareStore(care.path,clock=clock)
    rows=restarted.due(track=True)
    assert [r['id'] for r in rows]==[KEY] and not rows[0]['late']
    restarted.mark_spoken(KEY)
    assert CareStore(care.path,clock=clock).due(track=True)==[]


def test_a_reminder_that_came_due_while_off_is_said_late(tmp_path):
    care,clock=running(tmp_path)
    clock.now=DUE-300
    assert care.due(track=True)==[]
    # Off for fifteen minutes around the reminder.
    clock.now=DUE+600
    back=CareStore(care.path,clock=clock)
    rows=back.due(track=True)
    assert len(rows)==1 and rows[0]['late']
    assert rows[0]['text']=='Asha, this reminder was due at 6:30 PM: Water the plants.'
    back.mark_spoken(KEY)
    assert back.acknowledge_spoken('Reminder received.',clock.now+1)==KEY


def test_what_came_due_during_a_long_stop_is_reported_not_announced(tmp_path):
    care,clock=running(tmp_path)
    clock.now=DUE-300
    assert care.due(track=True)==[]
    # Off for three hours. Too late to say "this is your reminder".
    clock.now=DUE+3*3600
    back=CareStore(care.path,clock=clock)
    rows=back.due(track=True)
    assert len(rows)==1 and rows[0]['report']
    assert rows[0]['text']=='Asha, I was not able to give you this reminder: Water the plants, at 6:30 PM.'
    assert back.deliveries[KEY]['state']=='missed'
    report=rows[0]['id']
    # The report itself is repeated until it was played, then never again.
    clock.now+=RETRY_EVERY
    assert [r['id'] for r in back.due(track=True)]==[report]
    back.mark_spoken(report)
    assert back.spoken_reminder is None
    clock.now+=RETRY_EVERY
    assert back.due(track=True)==[]
    # The next day's reminder is an ordinary one.
    clock.now=DUE+86400+2
    assert back.due(track=True)[0]['text']=='Asha, this is your reminder: Water the plants.'


def test_several_missed_reminders_make_one_sentence(tmp_path):
    profile={'reminders':[{'at':'12:00','label':'Lunch'},{'at':'14:00','label':'Call Maria'},
                          {'at':'15:00','label':'Stretch'},{'at':'16:00','label':'Tea'},
                          {'at':'11:00','label':'Walk','repeat':'interval','on':'2026-12-10','every_minutes':30}]}
    care,clock=running(tmp_path,profile)
    clock.now=datetime(2026,12,10,10,50,tzinfo=ZONE).timestamp()
    assert care.due(track=True)==[]
    clock.now=datetime(2026,12,10,17,0,tzinfo=ZONE).timestamp()
    back=CareStore(care.path,clock=clock)
    rows=back.due(track=True)
    reports=[r for r in rows if r.get('report')]
    assert len(reports)==1
    text=reports[0]['text']
    assert text.startswith('I was not able to give you these reminders: ')
    assert 'Walk, 11 times' in text and 'Lunch, at 12:00 PM' in text and 'and 2 more' in text
    # The most recent tick of the short interval is still inside the window and is said late.
    assert [r['label'] for r in rows if not r.get('report')]==['Walk']


def test_spanish_and_hindi_wording(tmp_path):
    for locale,late,missed in (
            ('es_ES','Asha, este recordatorio era para las 6:30 PM: Water the plants.',
             'Asha, no pude darte este recordatorio: Water the plants, a las 6:30 PM.'),
            ('hi_IN','Asha, यह रिमाइंडर 6:30 PM का था: Water the plants.',
             'Asha, मैं आपको यह रिमाइंडर नहीं दे पाया: Water the plants, 6:30 PM.')):
        care,clock=running(tmp_path/locale,{**PLANTS,'reminder_locale':locale})
        clock.now=DUE-300
        care.due(track=True)
        clock.now=DUE+600
        assert CareStore(care.path,clock=clock).due(track=True)[0]['text']==late
        care,clock=running(tmp_path/(locale+'-long'),{**PLANTS,'reminder_locale':locale})
        clock.now=DUE-300
        care.due(track=True)
        clock.now=DUE+3*3600
        back=CareStore(care.path,clock=clock)
        assert back.due(track=True)[0]['text']==missed
        assert back.deliveries[KEY]['state']=='missed'


def test_no_report_without_a_record_of_the_last_check(tmp_path):
    # First start after an upgrade, or a deleted heartbeat: nothing is known
    # about the gap, so nothing is claimed about it.
    clock=Clock(DUE+3*3600)
    care=store(tmp_path,clock)
    assert care.last_checked() is None
    assert care.due(track=True)==[]
    assert care.last_checked()==clock.now
    care.checked.write_text('not json')
    assert CareStore(care.path,clock=clock).last_checked() is None


def test_never_played_within_half_an_hour_becomes_missed_and_is_reported(tmp_path):
    care,clock=running(tmp_path)
    clock.now=DUE+3
    assert len(care.due(track=True))==1
    offers=0
    while clock.now<DUE+3+LATE_WINDOW:
        clock.now+=20
        offers+=len(care.due(track=True))
    assert 25<=offers<=30
    clock.now+=20
    rows=care.due(track=True)
    assert care.deliveries[KEY]['state']=='missed'
    assert len(rows)==1 and rows[0]['report'] and 'Water the plants, at 6:30 PM' in rows[0]['text']
    # A late confirmation for the expired occurrence changes nothing.
    care.mark_spoken(KEY)
    assert care.deliveries[KEY]['state']=='missed' and care.spoken_reminder is None


def test_a_reminder_saved_after_todays_time_is_not_announced_as_late(tmp_path):
    clock=Clock(DUE+600)
    care=store(tmp_path,clock,None)
    care.due(track=True)
    care.save(PLANTS)
    assert care.deliveries[KEY]['state']=='skipped'
    clock.now+=10
    assert care.due(track=True)==[]
    clock.now=DUE+86400+1
    assert len(care.due(track=True))==1
    # Saved within two minutes of its time, it is still said. Editing another
    # field later does not skip a reminder that already existed.
    other=tmp_path/'other'
    clock=Clock(DUE+12)
    care=store(other,clock)
    assert [r['id'] for r in care.due(track=True)]==[KEY]
    third=tmp_path/'third'
    clock=Clock(SAVED)
    care=store(third,clock)
    care.due(track=True)
    clock.now=DUE+600
    care.save({**PLANTS,'name':'Asha Devi'})
    assert KEY not in care.deliveries
    assert len(care.due(track=True))==1


def test_a_paused_first_check_does_not_lose_the_gap(tmp_path):
    care,clock=running(tmp_path)
    clock.now=DUE-300
    care.due(track=True)
    clock.now=DUE+3*3600
    back=CareStore(care.path,clock=clock)
    assert back.due(paused=True,track=True)==[]
    clock.now+=10
    rows=back.due(track=True)
    assert len(rows)==1 and rows[0]['report']


def test_the_untracked_caller_behaves_as_before(tmp_path):
    care,clock=running(tmp_path)
    clock.now=DUE+3
    rows=care.due()
    assert rows[0]['text']=='Asha, this is your reminder: Water the plants.'
    assert care.deliveries[KEY]=={'at':clock.now,'state':'shown'}
    clock.now+=RETRY_EVERY+5
    assert care.due()==[]
    # No catch-up after ten minutes off.
    clock.now=DUE+86400+600
    assert CareStore(care.path,clock=clock).due()==[]


def test_heartbeat_is_small_private_and_removed_with_the_profile(tmp_path):
    care,clock=running(tmp_path)
    assert json.loads(care.checked.read_text())=={'at':SAVED}
    assert oct(care.checked.stat().st_mode & 0o777)=='0o600'
    clock.now=SAVED+30
    care.due(track=True)
    assert json.loads(care.checked.read_text())=={'at':SAVED}
    clock.now=SAVED+61
    care.due(track=True)
    assert json.loads(care.checked.read_text())=={'at':SAVED+61}
    care.delete()
    assert [p.name for p in tmp_path.iterdir()]==[]


def test_a_failing_disk_does_not_stop_a_tracked_reminder(tmp_path,monkeypatch):
    care,clock=running(tmp_path)
    def full(*args,**kwargs):
        raise OSError(28,'No space left on device')
    monkeypatch.setattr(care,'persist',full)
    clock.now=DUE+3
    rows=care.due(track=True)
    assert len(rows)==1 and care.storage_error
    care.mark_spoken(KEY)
    assert care.deliveries[KEY]['state']=='shown' and care.storage_error
    clock.now+=RETRY_EVERY
    assert care.due(track=True)==[]
