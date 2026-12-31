"""A private reminder is announced without its name. Fake clock, no speech."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from care_profile import CareStore, LATE_WINDOW, PRIVATE

ZONE=ZoneInfo('America/Los_Angeles')
SAVED=datetime(2026,12,10,9,0,tzinfo=ZONE).timestamp()
DUE=datetime(2026,12,10,18,30,tzinfo=ZONE).timestamp()
CLINIC={'at':'18:30','label':'Call the clinic','private':True}


def running(tmp_path,*rows,**profile):
    clock=lambda:clock.now
    clock.now=SAVED
    care=CareStore(tmp_path/'care-profile.json',clock=clock)
    care.save({'reminders':list(rows) or [CLINIC],**profile})
    assert care.due(track=True)==[]
    return care,clock


@pytest.mark.parametrize('locale',PRIVATE)
@pytest.mark.parametrize('track,after',[(True,3),(True,240),(False,3)])
def test_the_announcement_never_holds_the_name(tmp_path,locale,track,after):
    care,clock=running(tmp_path,reminder_locale=locale)
    clock.now=DUE-5
    care.due(track=track)
    clock.now=DUE+after
    row,=care.due(track=track)
    assert 'clinic' not in row['text'].lower() and row['label']==''
    care.mark_spoken(row['id'])
    assert care.private_details(recent=True)==[{'label':'Call the clinic','time':'6:30 PM'}]
    clock.now+=4000
    assert care.private_details()==[]


def test_details_survive_a_restart(tmp_path):
    care,clock=running(tmp_path)
    clock.now=DUE+3
    care.mark_spoken(care.due(track=True)[0]['id'])
    assert CareStore(care.path,clock=clock).private_details()[0]['label']=='Call the clinic'


def test_a_missed_one_is_reported_without_its_name(tmp_path):
    care,clock=running(tmp_path,CLINIC,{'at':'18:30','label':'Water the plants'})
    clock.now=DUE+LATE_WINDOW+3600
    later=CareStore(care.path,clock=clock)
    row,=later.due(track=True)
    assert 'clinic' not in row['text'] and 'Water the plants' in row['text'] and 'a private reminder, at 6:30 PM' in row['text']
    later.mark_spoken(row['id'])
    assert later.private_details()==[{'label':'Call the clinic','time':'6:30 PM'}]


def test_one_made_private_while_it_is_still_waiting(tmp_path):
    care,clock=running(tmp_path,{**CLINIC,'private':False})
    clock.now=DUE+3
    assert 'clinic' in care.due(track=True)[0]['text']
    care.save({'reminders':[CLINIC]})
    clock.now+=61
    row,=care.due(track=True)
    assert 'clinic' not in row['text']


def test_a_deleted_one_is_not_named_later(tmp_path):
    care,clock=running(tmp_path)
    clock.now=DUE+3
    care.due(track=True)
    care.save({'reminders':[]})
    clock.now=DUE+LATE_WINDOW+60
    assert care.due(track=True)==[]


def test_an_ordinary_profile_file_is_unchanged(tmp_path):
    care,_=running(tmp_path,{'at':'18:30','label':'Water the plants'})
    assert json.loads(care.path.read_text())['profile']['reminders']==[{'label':'Water the plants','at':'18:30'}]
