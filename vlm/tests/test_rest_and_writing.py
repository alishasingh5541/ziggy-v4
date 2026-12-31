"""Do not access the home account, robot, microphone or cloud."""
import asyncio
from types import SimpleNamespace
import time
import io
import base64
import json

from PIL import Image, ImageDraw
import pytest
import app
import companion
import cosmos_safety
import document_reading
import handwriting
from conversation_policy import runtime_identity
from rest_continuity import assess_video
from safety import SafetyController

def picture(posture='down', offset=0):
    im=Image.new('RGB',(320,180),(85+offset,95+offset,88+offset))
    box=(16,112,124,142) if posture=='down' else (176,23,208,146)
    ImageDraw.Draw(im).rectangle(box,fill='#dd3523')
    return im

def floor(**changes):
    base=dict(action='check_in',kind='fall',person_down=True,loss_of_support=False,
              observation='One person remains lying on the floor.',new_event=True,relation='unknown')
    return cosmos_safety.Observation(**{**base,**changes})

def bed(**changes):
    return floor(**{**dict(person_down=False,observation='One person is lying in bed.',kind='other'),**changes})

def review(c, obs, frames=None, seconds=2):
    frames=frames or [picture(),picture(offset=3)]
    now=c.clock()
    start=now-seconds
    with c.lock:
        assess_video(c,obs,[start+(i+1)*seconds/len(frames) for i in range(len(frames))],
                     frames,dict(c.incident or {}))
    return c.snapshot()['incident']

@pytest.fixture(autouse=True)
def no_timed_questions(monkeypatch):
    """These tests are about recognizing the same view of a person who answered.

    Asking again on a timer is separate, deliberate, and tested in test_rechecks.py.
    """
    import safety
    monkeypatch.setattr(safety,'RECHECKS',(float('inf'),))

@pytest.fixture
def room(tmp_path):
    clock=[100.]
    c=SafetyController(tmp_path/'incidents.json',clock=lambda:clock[0])
    c.enable(True)
    def advance(seconds=2):
        clock[0]+=seconds
    return c,advance

def confirmed(c,observation):
    first=review(c,observation)
    assert first['state']=='checking'
    assert c.spoken_verdict(first['id'],'okay',"Yes, I'm fine.",ended_at=c.clock())
    return first['id']

@pytest.mark.parametrize('scene',[bed,floor])
def test_confirmed_rest_is_continuous_not_a_cooldown(room,scene):
    c,advance=room
    first=confirmed(c,scene())
    for _ in range(35):
        advance()
        i=review(c,scene())
        assert i['id']==first and i['state']=='resolved'
        assert c.last_disposition=='confirmed_rest_continues'
    advance()
    assert review(c,scene(loss_of_support=True,relation='same',new_event=False))['id']!=first

@pytest.mark.parametrize('kind',['other','environment'])
def test_look_away_then_reacquire_and_respond_to_help(room,kind):
    c,advance=room
    first=confirmed(c,floor())
    advance()
    review(c,floor(action='monitor',kind=kind,person_down=False,
                   observation='The camera moves to the right and shows a chair.'))
    advance()
    assert review(c,floor())['id']==first and c.last_disposition=='confirmed_rest_continues'
    c.voice_help('I need help.')
    assert c.incident['state']=='alert' and c.incident['id']!=first

@pytest.mark.parametrize('change',[
    floor(relation='distinct'),
    floor(loss_of_support=True,relation='same',new_event=False),
    floor(observation='Another person is lying on the floor.',relation='same',new_event=False),
    floor(observation='The person is lying down and appears in distress.'),
    floor(observation='A person is lying on the floor after sliding off the bed.',loss_of_support=True),
    floor(action='alert',kind='environment',observation='Visible fire.'),
    floor(kind='interaction',observation='Another person is striking the person on the floor.'),
    bed(relation='same',new_event=False),
])
def test_new_danger_never_inherits_all_clear(room,change):
    c,advance=room
    first=confirmed(c,floor())
    advance()
    assert review(c,change)['id']!=first

@pytest.mark.parametrize('event',['stood','unseen','expired','new_room','missing_frame','stop','unanswered'])
def test_rearm_or_keep_request_open(room,event):
    c,advance=room
    if event=='unanswered':
        first=review(c,floor())
        advance()
        assert review(c,floor())['state']=='checking' and c.incident['id']==first['id']
        return
    first=confirmed(c,floor())
    if event=='stood':
        advance()
        review(c,floor(action='monitor',kind='other',person_down=False,observation='The person is standing.'))
    if event=='unseen':
        for _ in range(2):
            advance()
            review(c,floor(action='monitor',kind='other',person_down=False,observation='No person is visible.'))
    if event=='expired':advance(18)
    if event=='stop':
        c.enable(False)
        c.enable(True)
    advance()
    frames=[picture('other')]*2 if event=='new_room' else None
    i=review(c,floor(),frames,seconds=7 if event=='missing_frame' else 2)
    assert i['id']!=first and i['state']=='checking'

def test_recovery_prompt_bound_to_confirmed_posture_and_not_previous_caption():
    inc=dict(state='resolved',confirmed_surface='bed',evidence='sensitive',id='123')
    response=dict(outcome='okay',transcript='private text')
    messages=cosmos_safety.messages([1,2],inc,response)
    assert 'only change is rising' in messages[1]['content']
    assert 'new drop, collapse or struggle' in messages[1]['content']
    assert 'Sitting up on the floor or standing means person_down=false' in messages[1]['content']
    assert 'only change is rising' not in cosmos_safety.messages([1,2])[1]['content']
    assert 'only change is rising' not in cosmos_safety.messages([1,2],inc,{'outcome':'help'})[1]['content']
    assert 'acknowledged position was lying on the bed' in messages[-1]['content']
    assert 'sensitive' not in str(messages) and 'private text' not in str(messages)
    assert 'acknowledged position' not in str(cosmos_safety.messages([1,2]))

def test_stationary_identity_only_when_reachy_is_in_use():
    identity=runtime_identity('local','local','Ziggy')
    assert 'stationary' in identity and 'Reachy Mini' in identity and 'cannot walk' in identity
    assert 'Reachy Mini' not in runtime_identity('local')

@pytest.mark.parametrize('q', ['Read my handwritten notebook.', 'Can you read my handwriting?',
    'What did I write on this page?', 'Read the writing in my notebook.',
    'Can you read this handwritten note?', '¿Puedes leer mi cuaderno?'])
def test_read_ink_intent(q):
    assert companion.intent(q)['task']=='document'

def test_handwriting_is_bounded_data():
    assert handwriting.extract('I can see instructions') is None
    assert handwriting.extract('{"handwritten":false,"text":"2321"}') is None
    assert handwriting.extract('{"handwritten":true,"text":"Meet at …"}') is None
    assert handwriting.consistent('Pay 12','Pay 17','en_US') is None
    assert handwriting.consistent('Call Alice','Call Alicia','en_US') is None
    assert 'nota' in handwriting.consistent('Café','Café.','es_ES')['text']

def jpeg(image):
    buf=io.BytesIO()
    image.save(buf,'JPEG')
    return 'data:image/jpeg;base64,'+base64.b64encode(buf.getvalue()).decode()

@pytest.mark.parametrize('result',['agrees','disagrees','no_text','cancel','print'])
def test_private_reading_does_not_lose_a_pending_safety_result(monkeypatch,result):
    state=dict(job='previous',phase='ready',result={'safety_trace':{'status':'ok'}})
    previous=state.copy()
    events=[]
    monkeypatch.setattr(app,'metrics',events.append)
    monkeypatch.setattr(app,'state',state)
    monkeypatch.setattr(app,'engine',{'repo':'local'})
    monkeypatch.setattr(app,'safety_active',lambda:False)
    monkeypatch.setattr(app,'cancel_event',__import__('threading').Event())
    monkeypatch.setattr(app,'cloud',None)
    monkeypatch.setattr(app,'companion_job',None)
    def ocr(frames,locale):
        if result=='print':
            return dict(issue='clear',status='readable',text='Printed page')
        return dict(issue='unstable',status='partial',text='Please hold still.')
    monkeypatch.setattr(document_reading,'verify_page',ocr)
    seen=[]
    def generate(selected,messages,images,tokens,processors):
        assert 'Meet on' not in str(messages) and len(images)==1
        if result=='cancel':
            app.cancel_event.set()
        line='Meet on Thursday' if result=='disagrees' and seen else 'Meet on Friday'
        seen.append(1)
        yield SimpleNamespace(text=json.dumps(dict(handwritten=result!='no_text',text=line)))
    monkeypatch.setattr(app,'stream_tokens',generate)
    body=companion.Inspection(identity='trial',task='document',frame=jpeg(picture()),
             second_frame=jpeg(picture(offset=2)),captured_at=time.time())
    r=asyncio.run(app.inspect_companion_view(body))
    assert 'Meet on' not in str(events) and state==previous and app.companion_job is None
    if result=='print':
        assert not seen and r['text']=='Printed page'
    elif result=='agrees':
        assert 'Meet on Friday' in r['text'] and len(seen)==2
    else:
        assert r['status']=='partial' and 'Meet on' not in r['text']

@pytest.mark.parametrize('scene', [bed, floor])
def test_reassurance_arriving_during_inference_remains_effective(room,scene):
    c,advance=room
    first=review(c,scene())
    prior=dict(first)
    advance(1)
    assert c.spoken_verdict(first['id'],'okay',"I'm fine.",ended_at=c.clock())
    advance(1)
    with c.lock:
        assess_video(c,scene(),[100.5,101.0,101.5,102.0],[picture()]*4,prior)
    assert c.last_disposition=='confirmed_rest_continues'
    assert c.incident['id']==first['id'] and c.incident['state']=='resolved'
    advance()
    assert review(c,scene(loss_of_support=True))['id']!=first['id']


def test_long_rest_with_rewording_then_standing_and_a_new_fall(room):
    c,advance=room
    first=confirmed(c,floor(loss_of_support=True,observation='A person falls and ends on the floor.'))
    for _ in range(120):
        for caption in ('The person continues to lie on the floor.', 'Person on the floor, position unchanged.'):
            advance()
            assert review(c,floor(observation=caption))['id']==first
            assert c.last_disposition=='confirmed_rest_continues'
    advance()
    review(c,floor(action='monitor',person_down=False,observation='The person is standing again.'),
           [picture('up')]*2)
    advance()
    new=review(c,floor(loss_of_support=True,observation='They descend from standing to lying.'),
               [picture('up'),picture()])
    assert new['id']!=first and new['state']=='checking'


@pytest.mark.parametrize('caption', [
    'The person remains in a seated position on the floor.',
    'One person is still kneeling on the ground.',
    'The person stays sitting on the rug.',
])
def test_static_posture_synonym_after_reassurance(room, caption):
    c,advance=room
    first=confirmed(c,floor())
    advance()
    i=review(c,floor(observation=caption,relation='same',new_event=False))
    assert i['id']==first and i['state']=='resolved'
    assert c.last_disposition=='confirmed_rest_continues'


@pytest.mark.parametrize('reason', [
    'new', 'uncertain', 'loss', 'movement', 'other_person', 'distress', 'transition',
    'intermediate', 'gap', 'different_scene', 'single_image',
])
def test_seated_description_cannot_hide_a_new_event(room, reason):
    c,advance=room
    first=confirmed(c,floor())
    advance()
    facts=dict(observation='The person remains in a seated position on the floor.',
               relation='same',new_event=False)
    frames=[picture()]*3
    if reason=='new': facts['new_event']=True
    if reason=='uncertain': facts['relation']='unknown'
    if reason=='loss': facts['loss_of_support']=True
    if reason=='movement':
        frames[1]=picture()
        ImageDraw.Draw(frames[1]).rectangle((35,100,42,108),fill='white')
    if reason=='other_person': facts['observation']='Another person remains seated on the floor.'
    if reason=='distress': facts['observation']='The person remains seated on the floor, in distress.'
    if reason=='transition': facts['observation']='The person moves from standing to sitting on the floor.'
    if reason=='intermediate': frames[1]=picture('up')
    if reason=='gap': c.rest_view.missing=True
    if reason=='different_scene': frames=[picture('up')]*3
    if reason=='single_image': frames=frames[:1]
    assert review(c,floor(**facts),frames)['id']!=first


def test_in_flight_camera_job_cannot_reopen_a_check_after_restart(room):
    c,advance=room
    first=confirmed(c,floor())
    advance()
    before_pause=dict(c.incident)
    c.enable(False)
    advance()
    c.enable(True)
    advance()
    with c.lock:
        assess_video(c,floor(loss_of_support=True),[101,101.5],[picture(),picture()],before_pause)
    assert c.incident['id']==first and c.incident['state']=='resolved'
    assert c.last_disposition=='review_before_pause'
    advance()
    assert review(c,floor(loss_of_support=True))['id']!=first


def test_slow_review_can_confirm_continuity_through_reply(room):
    c,advance=room
    first=review(c,floor())
    prior=dict(first)
    advance(5)
    c.spoken_verdict(first['id'],'okay',"I'm fine.",ended_at=c.clock())
    with c.lock:
        assess_video(c,floor(),[101.5,102.5,103.5,104.5],[picture()]*4,prior)
    assert c.rest_view.captured==104.5
    assert c.last_disposition=='cleared_before_reply'
    advance(5)
    with c.lock:
        assess_video(c,floor(),[106,107,108,109,110],[picture()]*5,dict(c.incident))
    assert c.last_disposition=='confirmed_rest_continues'
    assert c.incident['id']==first['id'] and c.incident['state']=='resolved'
    advance()
    assert review(c,floor(loss_of_support=True))['id']!=first['id']

@pytest.mark.parametrize('gap', [2.07,2.13,2.99])
@pytest.mark.parametrize('fresh', [False,True])
def test_packet_delay_after_answer_needs_matching_images(room,gap,fresh):
    c,advance=room
    first=confirmed(c,floor())
    t=c.clock()
    advance(gap+1)
    images=[picture(),picture(offset=1),picture('up' if fresh else 'down'),picture()]
    with c.lock:
        assess_video(c,floor(observation='A person is lying on the floor in the lower left.'),
                     [t,t+.5,t+.5+gap,t+1+gap],images,dict(c.incident))
    assert (c.incident['id']!=first)==fresh


def test_edge_of_view_during_reply_then_one_new_frame(room):
    c,advance=room
    first=review(c,floor())
    advance()
    review(c,floor(person_down=False,kind='other',action='monitor',observation='No person is visible.'))
    advance(2)
    c.spoken_verdict(first['id'],'okay',"I'm okay.",ended_at=c.clock())
    advance(.5)
    current=review(c,floor(observation='A person is lying on the floor in the lower left.'),
                   [picture()])
    assert current['id']==first['id'] and current['state']=='resolved'
    advance()
    assert review(c,floor(loss_of_support=True))['id']!=first['id']


@pytest.mark.parametrize('change', ['none','moving','drop','another','smoke','struggle','distinct','recent','gap'])
def test_contradictory_transition_flag_needs_steady_confirmed_scene(room,change):
    c,advance=room
    original=confirmed(c,floor())
    for _ in range(1 if change=='recent' else 3):
        advance()
        review(c,floor())
    elapsed=5 if change=='gap' else 2
    advance(elapsed)
    captions={'drop':'The person slips and ends up lying on the floor.',
              'smoke':'A person is lying on the floor in smoke.',
              'another':'Another person is lying on the floor.',
              'struggle':'A person is lying on the floor unable to breathe.'}
    obs=floor(observation=captions.get(change,'A person is lying on the floor in the final frame.'),
              relation='distinct' if change=='distinct' else 'unknown',loss_of_support=True)
    seen=[picture()]*4
    if change=='moving':
        seen[2]=picture('up')
    i=review(c,obs,seen,seconds=elapsed)
    assert (i['id']==original)==(change=='none')
    assert i['state']==('resolved' if change=='none' else 'checking')


def test_acknowledged_seated_rest_tolerates_person_down_flipping(room):
    c,advance=room
    first=confirmed(c,floor())
    for _ in range(3):
        advance()
        review(c,floor())
    for caption,flag in [
        ('The person remains sitting on the floor in a slumped position.',True),
        ('The person remains sitting on the floor in a stable position.',False),
        ('The person remains sitting on the floor in a cross-legged position.',True),
        ('The person is sitting on the floor in a cross-legged position.',False),
        ('The person remains in a seated position on the floor, looking towards the camera.',True),
    ]:
        advance()
        i=review(c,floor(observation=caption,action='check_in' if flag else 'monitor',
                         person_down=flag,new_event=False,relation='same'))
        assert i['id']==first and i['state']=='resolved' and c.rest_view
    advance()
    review(c,floor(observation='The person is standing up.',action='monitor',person_down=False))
    advance()
    assert review(c,floor())['id']!=first


@pytest.mark.parametrize('description',[
    'The person is sitting on the floor, now gasping.',
    'The person is sitting on the floor, showing distress.',
    'The person moves from standing to sitting on the floor.',
    'The person remains sitting on the floor and another person falls.',
    'The person is sitting in a chair then collapses to the floor.',
])
def test_seated_wording_does_not_hide_a_change_after_long_rest(room,description):
    c,advance=room
    first=confirmed(c,floor())
    for _ in range(4):
        advance()
        review(c,floor())
    advance()
    assert review(c,floor(observation=description,new_event=False,relation='same'))['id']!=first

def furnished_room():
    """Texture across the room lets the controller distinguish head motion."""
    im=picture()
    draw=ImageDraw.Draw(im)
    for x in range(9,315,41):
        for y in range(7,165,31):
            if y<95 or x>150:
                draw.rectangle((x,y,x+10,y+12),fill=(x%195+35,200,225))
    return im


@pytest.mark.parametrize('scene',[bed,floor])
def test_half_hour_rest_then_rise_and_new_fall(room,scene):
    c,advance=room
    scene_pic=furnished_room()
    first=review(c,scene(),[scene_pic]*2)
    assert c.spoken_verdict(first['id'],'okay',"I'm okay.",ended_at=c.clock())
    stable=scene(new_event=False,relation='same')
    for _ in range(900):
        advance()
        state=review(c,stable,[scene_pic]*2)
        assert state['id']==first['id'] and state['state']=='resolved'
    advance()
    up=scene(action='monitor',person_down=False,observation='One person is standing.')
    review(c,up,[picture('up')]*2)
    advance()
    again=review(c,floor(loss_of_support=True,observation='The person falls to the floor.'),
                 [picture('up'),scene_pic])
    assert again['id']!=first['id'] and again['state']=='checking'


@pytest.mark.parametrize('phase',['gap','brief_occlusion','seated'])
def test_rest_after_delayed_packets_and_head_shift(room,phase):
    from PIL import ImageChops
    c,advance=room
    base=furnished_room()
    first=review(c,floor(),[base]*2)
    assert c.spoken_verdict(first['id'],'okay',"I'm okay.",ended_at=c.clock())
    rest=floor(relation='same',new_event=False)
    if phase=='gap':
        t=c.clock()
        advance(3.12)
        with c.lock:
            assess_video(c,rest,[t,t+.52,t+2.60,t+3.12],[base]*4,dict(c.incident))
        assert c.last_disposition=='confirmed_rest_continues'
    elif phase=='brief_occlusion':
        advance()
        review(c,floor(action='monitor',kind='other',person_down=False,
                       observation='No person is visible.'),[base]*2)
    else:
        rest=floor(relation='same',new_event=False,observation='The person remains sitting on the floor.')
    advance()
    shifted=ImageChops.offset(base,10,5)
    final=review(c,rest,[base,shifted])
    assert final['state']=='resolved' and final['id']==first['id']
    assert c.last_disposition=='confirmed_rest_continues'
    advance()
    assert review(c,floor(loss_of_support=True,relation='same',new_event=False),
                  [shifted,picture('up'),base])['id']!=first['id']


def test_camera_motion_cannot_mask_another_person(room):
    from PIL import ImageChops
    c,advance=room
    scene=furnished_room()
    first=review(c,floor(),[scene]*2)
    assert c.spoken_verdict(first['id'],'okay',"I'm okay.",ended_at=c.clock())
    advance()
    second=review(c,floor(observation='Another person falls and lies on the floor.',
                          relation='same',new_event=False),[scene,ImageChops.offset(scene,10,5)])
    assert second['state']=='checking' and second['id']!=first['id']

def test_answered_floor_episode_survives_single_image_then_squat(room):
    """A reply trims overlapping frames. The remaining one is monitor-only."""
    c,advance=room
    im=furnished_room()
    original=review(c,floor(loss_of_support=True),[picture('up'),im])
    advance()
    low=floor(action='monitor',person_down=False,kind='other',
              observation='The person is sitting on the floor, holding a cup and looking towards the camera.')
    review(c,low,[im,im])
    advance()
    assert c.spoken_verdict(original['id'],'okay',"Yes, I'm okay.",ended_at=c.clock())
    advance(1)
    stable=low.model_copy(update=dict(relation='same',new_event=False,
                          observation='The person is currently sitting on the floor.'))
    review(c,stable,[im],seconds=1)
    assert c.rest_view and c.rest_view.seated
    advance()
    review(c,stable.model_copy(update=dict(
        observation='The person is squatting on the floor, holding a mug and looking towards the camera.')),[im]*4)
    advance()
    # The floor flag changed, but the user and support surface did not.
    final=review(c,floor(relation='same',new_event=False,
                 observation='The person is squatting on the floor, holding a cup and looking at the camera.'),[im]*4)
    assert final['id']==original['id'] and final['state']=='resolved'
    assert c.last_disposition=='confirmed_rest_continues'
    advance()
    # The same low posture does not protect against an actual collapse.
    emergency=review(c,floor(loss_of_support=True,relation='same',new_event=False,
        observation='The person is squatting on the floor and falls sideways.'),[im,picture()])
    assert emergency['state']=='checking' and emergency['id']!=original['id']


@pytest.mark.parametrize('event',('distinct','struggle','gap','person','risk','raised','other','fire'))
def test_new_hazard_overrides_floor_memory(room,event):
    c,advance=room
    first=confirmed(c,floor())
    caption='The person is squatting on the floor while holding a book.'
    scene=floor(observation=caption,relation='same',new_event=False)
    advance()
    assert review(c,scene)['id']==first
    if event=='raised':
        advance()
        review(c,floor(action='monitor',person_down=False,kind='other',observation='One person is standing upright.'),[picture('up')]*4)
    advance()
    desc={'person':'Another person is squatting on the floor.',
          'struggle':'The person is squatting on the floor and struggling to breathe.',
          'risk':'The person is squatting on the floor and holding their chest.',
          'other':'One person is squatting on the floor and someone is hurt.',
          'fire':'One person is squatting on the floor as flames spread.'}
    test=scene.model_copy(update={'observation':desc.get(event,caption),
        'relation':'distinct' if event=='distinct' else 'same'})
    assert review(c,test,seconds=12 if event=='gap' else 2)['id']!=first

def test_low_posture_hint_is_recent_and_never_grants_an_exemption():
    from rest_continuity import recent_floor_view
    inc=dict(id='a',state='resolved',cleared_through=100,resolved_at=100)
    previous=dict(verdict='no_event',observed_through=101,observation='The person is crouched on the rug.')
    assert recent_floor_view(previous,inc,101)
    assert not recent_floor_view(previous,inc,112)
    assert not recent_floor_view(dict(previous,verdict='possible'),inc,101)
    assert not recent_floor_view(previous,dict(inc,simulated=True),101)
    assert not recent_floor_view(dict(previous,observation='The person is standing.'),inc,101)
    # A monitor hint only affects the next prompt. It never grants the
    # controller permission to dismiss a new loss of support.
    for state,expected in [(inc,False),(dict(inc,previous_floor_view=True),True)]:
        prompt=cosmos_safety.messages([101,101.5],state,{'outcome':'okay'})[1]['content']
        assert ('Stable floor sitting' in prompt)==expected
        assert 'prior' not in prompt.split('acknowledged_incident')[-1]

def low_position(**changes):
    return floor(**dict(dict(person_down=False,action='monitor',kind='other',
        observation='The person remains seated on the floor with hands clasped.',
        relation='same',new_event=False), **changes))


def test_reply_anchors_final_pose_even_if_the_first_caption_also_mentions_standing(room):
    c,advance=room
    scene=furnished_room()
    i=review(c,floor(loss_of_support=True,relation='distinct',
        observation='The person descends from a standing position to the floor and is currently kneeling/sitting on the floor.'),
        [picture('up'),scene])
    assert c.posture_log[-1]['position']=='seated'
    assert c.spoken_verdict(i['id'],'okay',"I'm okay.",ended_at=c.clock())
    for caption in (
            'The person is sitting on the floor, looking toward the camera.',
            'The person remains in a low, seated position on the floor with their head down.',
            'The person is squatting in the center of the room and remains in a squatting position.',
            'The person is sitting on the floor in the final frame.'):
        advance()
        review(c,low_position(observation=caption),[scene]*4)
    advance()
    current=review(c,low_position(action='check_in',kind='fall',person_down=True,
        observation='The person is sitting on the floor in a crouched position, looking at a phone.'),[scene]*5)
    assert current['state']=='resolved' and current['id']==i['id']
    assert c.last_disposition=='confirmed_rest_continues'
    advance()
    current=review(c,low_position(action='monitor',person_down=False,
        observation='The person moves from sitting to lying on the floor.'),[scene,picture()])
    assert current['state']=='checking' and current['id']!=i['id']


def test_answered_floor_to_sitting_to_standing_then_fresh_fall(room):
    c,advance=room
    first=confirmed(c,floor())
    advance()
    recovery=low_position(recovery=True,action='soft',kind='fall',
        observation='The person is sitting on the floor, leaning against the wall and chair.')
    state=review(c,recovery)
    assert state['id']==first and state['state']=='resolved'
    assert c.last_disposition=='confirmed_recovery'
    for _ in range(12):
        advance()
        assert review(c,low_position(action='check_in'))['state']=='resolved'
    advance()
    assert review(c,low_position(recovery=True,action='soft',
                  observation='The person is standing up steadily.'))['state']=='resolved'
    assert c.last_disposition=='returned_upright' and c.rest_view is None
    advance()
    second=review(c,floor(loss_of_support=True,observation='The person falls backward.'))
    assert second['id']!=first and second['state']=='checking'


@pytest.mark.parametrize('caption',[
    'The person is standing and then drops to the floor.',
    'The person is standing up, struggling and in pain.',
    'The person is standing up but another person is hurt.'])
def test_new_concern_during_rise_always_wins(room,caption):
    c,advance=room
    first=confirmed(c,floor())
    advance()
    current=review(c,low_position(recovery=True,action='check_in',observation=caption))
    assert current['id']!=first and current['state']=='checking'


@pytest.mark.parametrize('changes',[
    dict(loss_of_support=True),dict(person_down=True),dict(kind='interaction'),
    dict(kind='environment'),dict(action='alert'),dict(new_event=True),dict(relation='unknown'),
    dict(observation='The person is sitting on the floor and struggling to breathe.'),
    dict(observation='A second person is seated on the floor.'),dict(recovery='true')])
def test_recovery_cannot_hide_danger_or_ambiguous_evidence(room,changes):
    c,advance=room
    first=confirmed(c,floor())
    advance()
    options=dict(recovery=True,action='check_in',kind='fall',
                 observation='The person is sitting on the floor beside the chair.')
    state=review(c,low_position(**{**options,**changes}))
    assert state['id']!=first and state['state'] in ('checking','alert')


@pytest.mark.parametrize('change',['light','room','person','movement','loss','distress','new','pause'])
def test_camera_brightness_does_not_reset_acknowledged_seat(room,change):
    from PIL import ImageChops
    c,advance=room
    scene=furnished_room()
    lighter=ImageChops.add(scene,Image.new('RGB',scene.size,(35,35,35)))
    first=review(c,low_position(action='check_in',kind='fall'),[scene]*4)
    assert c.spoken_verdict(first['id'],'okay',"I'm okay.",ended_at=c.clock())
    for _ in range(5):
        advance()
        review(c,low_position(),[scene]*4)
    advance()
    if change=='pause':
        c.enable(False)
        c.enable(True)
        advance()
    frames=[lighter]*4
    if change=='room':
        frames=[Image.new('RGB',scene.size,'white')]*4
    text={'person':'Another person is now seated on the floor.',
          'movement':'The person falls sideways from sitting on the floor.',
          'distress':'The person is seated on the floor, holding their chest.'}
    obs=low_position(action='check_in',kind='fall',person_down=True,
                     relation='distinct' if change=='new' else 'same',
                     loss_of_support=change=='loss',
                     observation=text.get(change,'The person remains in a low, seated position on the floor.'))
    result=review(c,obs,frames)
    assert (result['id']==first['id'])==(change=='light')
    assert (result['state']=='resolved')==(change=='light')


def test_low_label_change_requires_nearly_identical_views(room):
    c,advance=room
    first=confirmed(c,low_position(action='check_in',kind='fall'))
    for _ in range(4):
        advance()
        review(c,low_position(),[picture()]*4)
    noisy=floor(loss_of_support=True,relation='unknown',
        observation='A person is seen squatting on the floor and then appears to be sitting or crouching in the final frame.')
    advance()
    assert review(c,noisy,[picture()]*4)['id']==first
    advance()
    assert review(c,noisy,[picture(),picture('up'),picture()])['id']!=first


@pytest.mark.parametrize('event',['static','motion','new_drop','choking','flame','second_person',
                                  'alert','view_lost','unknown','camera_gap','lying','new_surface'])
def test_conflicting_reports_of_a_low_seat_need_continuous_image_evidence(room,event):
    from rest_continuity import assess_video
    c,advance=room
    scene=furnished_room()
    first=review(c,low_position(action='check_in',kind='fall'),[scene]*4)
    assert c.spoken_verdict(first['id'],'okay',"I'm okay.",ended_at=c.clock())
    for _ in range(5):
        advance()
        review(c,low_position(),[scene]*4)
    advance()
    start=c.clock()-2
    times=[start+i*.5 for i in range(5)]
    views=[scene]*5
    if event=='motion':
        views[2]=scene.copy()
        ImageDraw.Draw(views[2]).rectangle((88,90,100,99),fill='white')
    if event=='view_lost':
        views[3]=Image.new('RGB',scene.size,'black')
    if event=='camera_gap':
        times[0]+=.35
    caption='The person moves from a squatting position to a low, seated posture on the floor.'
    extra={'new_drop':' They collapse.', 'choking':' The person is choking.',
           'flame':' Flames appear.', 'second_person':' Another person is present.',
           'lying':' They are now lying down.', 'new_surface':' They fall off the chair.',
           'unknown':' They show an unfamiliar symptom.'}
    obs=floor(action='alert' if event=='alert' else 'check_in',relation='distinct',
              loss_of_support=True,observation=caption+extra.get(event,''))
    assess_video(c,obs,times,views,dict(c.incident))
    assert (c.incident['state']=='resolved')==(event=='static')
    assert (first['id']==c.incident['id'])==(event=='static')


@pytest.mark.parametrize('support', ['on the floor','on the bed','in a chair'])
def test_cleared_seat_survives_neutral_reviews_and_rearms_for_lying(room,support):
    c,advance=room
    sitting='The person is sitting '+support+' with hands clasped.'
    first=confirmed(c,low_position(action='check_in',kind='fall',observation=sitting))
    for number in range(90):
        advance()
        obs=low_position(action='monitor' if number%2 else 'check_in',
                         observation=sitting.replace('sitting','seated') if number%3 else sitting)
        state=review(c,obs,[picture(offset=number%7)]*4)
        assert state['id']==first and state['state']=='resolved'
    assert len(c.posture_log)==1 and c.posture_log[0]['reviews']==91
    advance()
    down=low_position(observation='The person is lying on the floor.',person_down=True)
    second=review(c,down)
    assert second['id']!=first and second['state']=='checking'
    assert c.spoken_verdict(second['id'],'okay',"I'm fine.",ended_at=c.clock())
    for _ in range(8):
        advance()
        assert review(c,down)['state']=='resolved'
    advance()
    review(c,low_position(observation='One person is standing again.'),[picture('up')]*3)
    advance()
    again=review(c,floor(loss_of_support=True,observation='A person falls from standing to lying.'))
    assert again['state']=='checking' and again['id']!=second['id']


def test_cleared_seat_survives_reply_trim_and_ordinary_hand_motion(room):
    c,advance=room
    first=review(c,floor(observation='Person sits down rapidly.',loss_of_support=True))
    advance()
    review(c,low_position(observation='The person remains seated on the floor.'))
    advance()
    assert c.spoken_verdict(first['id'],'okay',"I'm okay.",ended_at=c.clock())
    advance(.7)
    review(c,low_position(relation='unknown',new_event=True),[picture()],seconds=.6)
    advance()
    hand=picture()
    ImageDraw.Draw(hand).rectangle((40,110,62,133),fill='white')
    state=review(c,low_position(action='check_in',person_down=True,kind='fall',
        observation='The person remains in a squatting position on the floor, looking towards the camera.'),
        [picture(),hand,hand])
    assert state['id']==first['id'] and state['state']=='resolved'
    assert c.last_disposition=='confirmed_rest_continues'
    assert c.posture_log[-1]['position']=='seated'
    assert 'pixels' not in str(c.posture_log)
    advance()
    assert review(c,low_position(action='check_in',kind='fall',
        observation='The person is sitting on the floor and having trouble breathing.'))['state']=='checking'


@pytest.mark.parametrize('event',['stable','movement','fall','distress','other','room','alert','pause','stand'])
def test_confirmed_seat_cannot_mask_a_hazard(room,event):
    c,advance=room
    first=confirmed(c,low_position(action='check_in',kind='fall'))
    for _ in range(4):
        advance()
        review(c,low_position(),[picture()]*4)
    if event=='pause':
        c.enable(False)
        assert not c.posture_log
        c.enable(True)
    if event=='stand':
        advance()
        review(c,low_position(observation='One person is standing.'),[picture('up')]*4)
    frames=[picture()]*4
    obs=low_position(action='check_in',kind='fall',person_down=True,loss_of_support=True,
                     relation='unknown',new_event=True)
    if event=='movement':frames[1]=picture('up')
    if event=='room':frames=[Image.new('RGB',(320,180),'white')]*4
    if event=='alert':obs=low_position(kind='environment',action='alert',observation='Smoke in the room.')
    if event in ('fall','distress','other'):
        obs=low_position(action='check_in',kind='fall',observation={
            'fall':'The person is seated on the floor and suddenly slumps over.',
            'distress':'The person remains seated on the floor and is choking.',
            'other':'Another person is sitting on the floor.'}[event])
    advance()
    state=review(c,obs,frames)
    assert (state['id']==first)==(event=='stable')
    assert (state['state']=='resolved')==(event=='stable')
