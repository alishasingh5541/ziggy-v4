"""A damaged file or a failing disk must not silence reminders or stop Ziggy starting."""
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from care_profile import CareStore

DUE=datetime(2026,12,10,18,30,12,tzinfo=ZoneInfo('America/Los_Angeles')).timestamp()
PLANTS={'name':'Asha','reminders':[{'at':'18:30','label':'Water the plants'}]}


def store(tmp_path,clock=DUE):
    return CareStore(tmp_path/'care-profile.json',clock=lambda:clock)


def test_clean_start_reports_no_recovery_and_keeps_a_previous_copy(tmp_path):
    first=store(tmp_path)
    assert first.recovered is None
    first.save(PLANTS)
    assert not first.previous.exists()  # nothing was replaced yet
    first.save({**PLANTS,'name':'Asha Devi'})
    assert json.loads(first.previous.read_text())['profile']['name']=='Asha'
    assert oct(first.previous.stat().st_mode & 0o777)=='0o600'
    assert store(tmp_path).recovered is None


@pytest.mark.parametrize('damage',['','{"profile": {"name": "As','[]','{"profile": 7}',
                                   '{"deliveries": {}}','{"profile": {}, "deliveries": []}','\x00\x00\x00'])
def test_damaged_file_falls_back_to_the_previous_copy(tmp_path,damage):
    first=store(tmp_path)
    first.save(PLANTS)
    first.save({**PLANTS,'name':'Asha Devi'})
    first.path.write_text(damage)
    again=store(tmp_path)
    assert again.recovered=='previous'
    assert again.profile.name=='Asha' and again.profile.reminders[0].label=='Water the plants'
    assert again.damaged.read_text()==damage  # set aside for a helper, not lost
    # The recovered copy is back under the usual name for the next start.
    assert json.loads(again.path.read_text())['profile']['name']=='Asha'
    assert store(tmp_path).recovered is None
    assert [r['label'] for r in again.due()]==['Water the plants']


def test_damaged_file_with_no_previous_copy_starts_empty_instead_of_failing(tmp_path):
    path=tmp_path/'care-profile.json'
    path.write_text('{not json')
    fresh=store(tmp_path)
    assert fresh.recovered=='empty'
    assert fresh.profile.reminders==[] and fresh.due()==[]
    assert not path.exists() and fresh.damaged.read_text()=='{not json'
    fresh.save(PLANTS)
    assert store(tmp_path).profile.name=='Asha'


def test_damaged_previous_copy_is_not_trusted(tmp_path):
    first=store(tmp_path)
    first.save(PLANTS)
    first.save(PLANTS)
    first.path.write_text('{')
    first.previous.write_text('{')
    assert store(tmp_path).recovered=='empty'


def test_deleting_the_profile_removes_every_copy(tmp_path):
    first=store(tmp_path)
    first.save(PLANTS)
    first.save(PLANTS)
    first.path.write_text('{')
    again=store(tmp_path)
    again.save(PLANTS)
    assert again.path.exists() and again.previous.exists() and again.damaged.exists()
    again.delete()
    assert [p.name for p in tmp_path.iterdir()]==[]


def test_reminder_is_still_returned_when_the_disk_cannot_be_written(tmp_path,monkeypatch):
    care=store(tmp_path)
    care.save(PLANTS)
    def full(*args,**kwargs):
        raise OSError(28,'No space left on device')
    monkeypatch.setattr(care,'persist',full)
    rows=care.due()
    assert [r['label'] for r in rows]==['Water the plants'] and care.storage_error
    # Still exactly once in this session.
    assert care.due()==[]
    care.mark_spoken(rows[0]['id'])
    assert care.acknowledge_spoken('Reminder received.',DUE)==rows[0]['id']
    monkeypatch.undo()
    care.clock=lambda:DUE+86400
    assert len(care.due())==1 and not care.storage_error


def test_failed_save_of_an_edit_still_reports_failure(tmp_path,monkeypatch):
    care=store(tmp_path)
    care.save(PLANTS)
    def full(*args,**kwargs):
        raise OSError(28,'No space left on device')
    monkeypatch.setattr(care,'persist',full)
    with pytest.raises(OSError):
        care.save({**PLANTS,'name':'Changed'})
    assert care.profile.name=='Asha'


def test_write_is_flushed_to_disk_before_it_replaces_the_file(tmp_path,monkeypatch):
    care=store(tmp_path)
    synced=[]
    real=os.fsync
    def spy(fd):
        synced.append(os.fstat(fd).st_size)
        return real(fd)
    monkeypatch.setattr(os,'fsync',spy)
    care.save(PLANTS)
    assert synced and synced[0]>0
