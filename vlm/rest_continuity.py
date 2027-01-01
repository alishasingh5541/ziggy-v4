"""Short-lived visual continuity for an explicitly answered rest posture.

Images never enter an incident, metric or file. The comparison uses a small
in-memory colour grid of the last down view. It does not identify a person.
"""
from dataclasses import dataclass
import re

import numpy as np
from PIL import Image

# Upper bound on time out of view, measured at capture, not inference.
MAX_REACQUIRE = 9.0
# A camera packet can miss several half-second samples. Only a verified
# matching down view may bridge this gap. The general safety gate stays at 2s.
MAX_MATCH_GAP = 3.0
# These cues can only *block* suppression. Never equate a word like "bed" with safety.
CHANGE = re.compile(
    r"\b(?:another|second person|different person|two|multiple|people|others?|new person|"
    r"gets? up|stood|standing|upright|seated|sitting|rises?|walking|steps?|kneeling|"
    r"crouch(?:ed|ing)?|squat(?:s|ting)?|hurt|chest|someone|fall(?:s|ing)?|fell|flops?|collaps\w*|slipp?\w*|descend\w*|descent|drops?|"
    r"slid(?:ing)?|buckl\w*|stumble\w*|tumbles?|hit\w*|slides?|rolls? off|edge|"
    r"distress\w*|unresponsive|shak\w*|jerk\w*|struggl\w*|gasp\w*|pain|injur\w*|"
    r"blood|bleed\w*|smoke|fire|flames?|chok\w*|violence|attack\w*|help|seizure)\b", re.I)
DOWN = re.compile(r"\b(?:lying|lie|lies|laying|lays|reclin\w*|prone|supine|horizontal|"
                  r"asleep|sleeping|resting|remains down|still down|flat)\b", re.I)
FLOOR = re.compile(r"\b(?:floor|ground|rug|carpet|mat)\b", re.I)
BED = re.compile(r"\b(?:on|in|across)\s+(?:the |a |their |his |her )?(?:bed|mattress)\b",re.I)
MISSING = re.compile(r"\b(?:no (?:person|one|people)|out of (?:view|frame)|empty room|"
                     r"camera (?:moves?|pans?|shifts?|turns?)|view (?:is )?obscured)\b", re.I)


# A single continuing rest can alternate between sitting and lying. Require
# Gemma to explicitly link it to the answered event. A posture-only vocabulary
# is a veto on any new activity, never the evidence used to clear an incident.
SEATED={'seated','sitting','kneeling','crouched','crouching','squatting'}
REST_DESCRIPTORS=SEATED | set("""
    stays stable posture cross-legged slumped looking facing towards toward camera
    upon reclined place area quietly calmly unchanged continues crossed legs with
    currently while forward directly resting supported low
""".split())


def floor_seat(obs):
    """Passive posture can be described with small variations between batches."""
    if (obs.action not in ('monitor','check_in') or obs.kind not in ('fall','other')
            or obs.loss_of_support is not False or obs.person_down is None
            or not FLOOR.search(obs.observation)):
        return False
    text=obs.observation.casefold()
    # Incidental objects do not change posture. Keep unknown actions or
    # potential hazards out of this narrow class, even if the model says same.
    text=re.sub(r'\bholding (?:a |an |the |their )?(?:cup|mug|glass|bottle|phone|book|paper|pen|remote)\b','',text)
    words=text.replace(',',' ').rstrip('.').split()
    return (words.count('person')==1 and bool(SEATED.intersection(words))
            and set(words)<=STATIC_WORDS | REST_DESCRIPTORS)


def recent_floor_view(previous, incident, first):
    """One factual hint for the model. Never authorize a duplicate veto from it."""
    if not previous or not incident or incident.get('state')!='resolved':
        return False
    end=previous.get('observed_through',0)
    caption=previous.get('observation','')
    return bool(previous.get('verdict')=='no_event' and
                not incident.get('simulated') and incident.get('cleared_through') is not None and
                incident['cleared_through']<=end<=first<=end+MAX_MATCH_GAP and
                FLOOR.search(caption) and SEATED.intersection(re.findall(r'\w+',caption.casefold())))


def continuing_floor_seat(obs):
    return obs.relation=='same' and obs.new_event is False and floor_seat(obs)


def surface(obs):
    if (obs.kind in ('environment', 'interaction') or obs.action=='alert'
            or obs.concern not in ('Possible safety concern','fall','safety concern')):
        return None
    if obs.person_down is True or (FLOOR.search(obs.observation) and
                                    SEATED.intersection(re.findall(r'\w+',obs.observation.casefold()))):
        return 'floor'
    if DOWN.search(obs.observation):
        if FLOOR.search(obs.observation):
            return 'floor'
        if BED.search(obs.observation):
            return 'bed'
    return None


def grid(image):
    return np.asarray(image.convert('RGB').resize((64,36), Image.Resampling.BOX), dtype=np.int16)


def matches(previous, current):
    # Local as well as global change matters. An unchanged wall cannot hide
    # a new person in one corner. Allow mild exposure drift and JPEG noise.
    delta=current-previous
    delta=np.abs(delta-np.clip(np.median(delta,axis=(0,1)), -10, 10)).mean(axis=2)
    return (delta.mean()<9 and (delta>34).mean()<.045
            and delta.reshape(6,6,8,8).mean(axis=(1,3)).max()<34)


def registered(reference, view):
    """Remove only a small coherent camera translation, never independent motion.

    Both inputs are the existing 64 by 36 grids. Estimate movement from the
    whole field and require agreement across multiple quadrants. A moving
    person against a stationary background must not register as a camera pan.
    """
    import cv2
    if np.max(np.abs(view-reference))<=12:
        return view
    a=reference.mean(axis=2).astype(np.float32)
    b=view.mean(axis=2).astype(np.float32)
    (dx,dy),confidence=cv2.phaseCorrelate(a,b)
    if not (confidence>=.35 and abs(dx)<=3.4 and abs(dy)<=2.4):
        return view
    x,y=round(dx),round(dy)
    if not x and not y:
        return view
    # Compare the overlapping region. Ignore newly revealed borders for
    # motion estimation only. All hazard decisions use uncropped images.
    shifted=np.roll(view,(-y,-x),axis=(0,1))
    before=np.abs(reference-view).mean(axis=2)[3:-3,4:-4]
    after=np.abs(reference-shifted).mean(axis=2)[3:-3,4:-4]
    def quadrants(delta):
        return delta.reshape(2,15,2,28).mean(axis=(1,3))
    prior,now=quadrants(before),quadrants(after)
    if np.count_nonzero((prior>3)&(now<prior*.6))<3:
        return view
    if x>0: shifted[:, -x:]=reference[:, -x:]
    if x<0: shifted[:, :-x]=reference[:, :-x]
    if y>0: shifted[-y:]=reference[-y:]
    if y<0: shifted[:-y]=reference[:-y]
    return shifted


def rest_evidence(old,obs,images):
    """Verify a continuing, answered episode independently of the general cooldown."""
    seated=continuing_floor_seat(obs)
    # A single frame after trimming pre-reply images may *preserve* a
    # matching monitor view. It cannot veto a newly requested check.
    if seated and (old.missing or (len(images)<2 and obs.action!='monitor')):
        return False,False
    if not (seated or DOWN.search(obs.observation) or
            (obs.person_down is True and FLOOR.search(obs.observation))):
        return False,False
    if MISSING.search(obs.observation):
        return False,False
    # With an explicit same-event decision, tolerate normal head tracking.
    # Never apply this to a new drop, a different person or an uncertain verdict.
    same=(obs.relation=='same' and obs.new_event is False and obs.loss_of_support is False)
    views=[grid(im) for im in (images[-2:] if old.missing else images)]
    if same:
        views=[registered(old.pixels,v) for v in views]
    if not all(matches(old.pixels,v) for v in views):
        return False,False
    if seated and ((old.confirmations<2 and obs.action!='monitor') or 'slump' in obs.observation.lower()):
        # After an answer, don't treat tiny exposure fluctuations as a new
        # seated event. A localized sharp change still warrants a fresh check.
        for view in views:
            change=np.abs(view-views[-1])
            if change.max()>65 or (change>18).mean()>.03:
                return False,False
    return True,seated


@dataclass
class RestView:
    incident: str
    surface: str
    captured: float
    pixels: np.ndarray
    missing: bool = False
    confirmations: int = 0
    seated: bool = False

    def current(self, incident, times):
        return (bool(incident) and self.incident==incident.get('id') and not incident.get('simulated')
                and incident.get('state')=='resolved' and incident.get('cleared_through') is not None
                and 0 <= times[-1]-self.captured <= MAX_REACQUIRE
                and times[0] <= max(self.captured,incident.get('resolved_at',0))+ (MAX_REACQUIRE if self.missing else MAX_MATCH_GAP)
                and all(0 < b-a <= MAX_MATCH_GAP for a,b in zip(times,times[1:])))


# Only short, single-person descriptions consisting entirely of posture
# and location. Any other word (especially an action) keeps the alert.
STATIC_WORDS=frozenset("""
    a an the one person is remains still appears lying lies flat horizontal reclining supine prone
    on at in of and bed mattress floor ground carpet rug mat near side corner center
    right left lower upper top bottom front back same position frame image view
    first second third last final throughout all frames images
""".split())


# The semantic record outlives the much stricter pixel comparison. Only a
# positive, supported description may extend a cleared posture. Other hazards
# and ambiguous actions cannot become a blanket exception for a person at rest.
UPRIGHT = re.compile(r"\b(?:stand(?:s|ing)?|stood|walk(?:s|ing)?|gets? up|rises?)\b",re.I)
LYING = re.compile(r"\b(?:lying|lies?|laying|horizontal|prone|supine|flat|sleeping|asleep|reclining)\b",re.I)
SUPPORT = re.compile(r"\b(chair|sofa|couch|armchair|wheelchair)\b",re.I)
DETAILS = set("""
    their his her hands clasped lap folded stationary sequence consistent camera
    head down beside backrest comfortably directly posture gently smiling gaze
    sofa couch chair armchair wheelchair supported leans leaning slightly relaxed
    facing sideways eyes open closed toward towards turned looking over still
    visible he she man woman turned resting recliner upright room quiet calmly remaining
    seen hunched wall against
""".split())

# Only passive object phrases. "Grabbing their chest", "dropping a phone",
# etc. do not qualify. Unknown actions still pass through to safety.
PASSIVE_OBJECT = re.compile(
    r"\b(?:looking (?:down )?at|holding) (?:a |an |the |their |his |her )?"
    r"(?:cup|mug|glass|bottle|phone|book|paper|pen|remote)\b", re.I)


def position(obs):
    text=obs.observation.lower()
    if MISSING.search(text) or obs.action=='view_uncertain':
        return 'unknown',None
    # Prefer explicit posture to person_down. That bit often flips from one
    # batch to another for a person sitting on the floor.
    # The observer describes both ends of a transition. Remember the END.
    # Keep the full statement for hazard evaluation below.
    final=re.split(r'\b(?:to|into|ending in|now|currently|then)\s+',text)[-1]
    landed=re.search(r'\b(?:sitting|seated|kneeling|crouch(?:ed|ing)|squatting|lying|prone|supine)\b',final)
    if landed:
        text=final
    words=set(re.findall(r'\w+',text))
    support=('floor' if FLOOR.search(text) else 'bed' if BED.search(text) else
             'seat' if SUPPORT.search(text) else None)
    if (support is None and words & SEATED and FLOOR.search(obs.observation)
            and not (BED.search(obs.observation) or SUPPORT.search(obs.observation))):
        support='floor'
    if UPRIGHT.search(text):
        return 'upright',None
    if LYING.search(text):
        return 'lying',support
    if words & SEATED:
        return 'seated',support
    if obs.person_down is True and FLOOR.search(text):
        return 'lying','floor'
    return 'unknown',None


def stated_position(obs):
    """The same answer from the posture and surface the vision model reported."""
    support=obs.surface if obs.surface in ('floor','bed','seat') else None
    if obs.posture=='standing':
        return 'up',None
    if obs.posture=='lying' and support=='floor' and obs.person_down is False:
        return None,None  # It contradicts itself. Wait for the next review.
    if obs.posture in ('lying','slumped') or (obs.posture in ('sitting','kneeling') and support=='floor'):
        return 'down',support
    if obs.posture=='sitting' and support:
        return 'up',support
    return None,None


def down_or_up(obs):
    """(posture, support) for SafetyController.see. Any doubt is (None, None).

    The vision model says where the person is. Reading its sentence for words
    is only for a review that left those two answers out.

    A helper standing beside a person on the floor must not read as that
    person getting up, so the explicit person_down answer is looked at first.
    """
    if obs.person_down is not True and obs.action!='view_uncertain' and obs.posture and obs.surface:
        return stated_position(obs)
    text=obs.observation
    others=re.search(r'\b(?:another|others?|second|two|people|persons|helper|visitor|someone)\b',text,re.I)
    if obs.person_down is True:
        return 'down','floor'
    if obs.action=='view_uncertain':
        return None,None
    if others and FLOOR.search(text) and (LYING.search(text) or re.search(r'\b(?:down|low|seated|sitting)\b',text,re.I)):
        return ('down','floor') if obs.person_down is None else (None,None)
    pose,support=position(obs)
    if pose=='upright':
        return 'up',None
    if pose=='lying' or (pose=='seated' and support=='floor'):
        return 'down',support
    if re.search(r'\bslump\w*',text,re.I) and not MISSING.search(text):
        return 'down',support or ('seat' if SUPPORT.search(text) else None)
    if pose=='seated' and support:
        return 'up',support
    return None,None


def remember_position(controller, obs, captured, incident, *, verified_support=None):
    log=controller.posture_log
    if log and captured<=log[-1]['last']:
        return
    label,support=position(obs)
    if support is None and label=='seated' and verified_support=='floor':
        support=verified_support
    identity=incident.get('id')
    if log:
        last=log[-1]
        # One "squatting" summary may omit "on the floor". Preserve the
        # known surface for a single overlapping view of the same posture,
        # never across a gap, a new incident or a transition.
        if (support is None and label=='seated' and last['position']==label
                and last['incident']==identity and last['support']=='floor'
                and captured-last['last']<=MAX_MATCH_GAP and not last.get('inferred_surface')
                and obs.loss_of_support is False and obs.relation!='distinct'
                and not re.search(r'\b(?:out of|another|multiple|change[sd]?|struggl\w*)\b',obs.observation,re.I)):
            support='floor'
            last['inferred_surface']=True
        else:
            last.pop('inferred_surface',None)
        if (last['incident']==identity and last['position']==label and last['support']==support
                and captured-last['last']<=MAX_REACQUIRE):
            last['last']=captured
            last['reviews']+=1
            return
    log.append(dict(position=label,support=support,incident=identity,
                    since=captured,last=captured,reviews=1))
    del log[:-32]


def cleared_position(controller, incident, times):
    if (not controller.posture_log or incident.get('state')!='resolved'
            or incident.get('cleared_through') is None or incident.get('simulated')
            or incident.get('hazard') not in ('fall','safety concern')
            or controller.health=='assessment failed'):
        return None
    last=controller.posture_log[-1]
    if (last['incident']!=incident['id'] or last['position'] not in ('seated','lying')
            or (last['since']>incident['cleared_through'] and not last.get('confirmed_recovery'))
            or not 0<=times[-1]-last['last']<=MAX_REACQUIRE
            or times[0]>last['last']+MAX_MATCH_GAP
            or any(not 0<b-a<=MAX_MATCH_GAP for a,b in zip(times,times[1:]))):
        return None
    return last


def supported_recovery(last, obs, times, images, prior, incident):
    """Carry an existing all-clear through an explicitly observed sit-up or rise.

    The observer owns the interpretation. No image gap, unresolved check,
    new hazard, unsupported assumption about identity, or positive fall fact
    is allowed to inherit an earlier answer.
    """
    pose,where=position(obs)
    rising=pose=='upright'
    return bool(last and incident and prior.get('state')=='resolved'
                and prior.get('id')==incident['id']==last['incident']
                and last['support'] in ('floor','bed')
                and (rising or (last['position']=='lying' and pose=='seated' and where==last['support']))
                and obs.recovery and obs.action in ('monitor','soft','check_in')
                and obs.kind in ('fall','other') and obs.relation=='same' and not obs.new_event
                and obs.concern in ('Possible safety concern','fall','safety concern')
                and obs.loss_of_support is False and obs.person_down is False
                and len(images)==len(times)>=2 and times[-1]>last['last']
                and times[0]-last['last']<=2 and max(b-a for a,b in zip(times,times[1:]))<=2
                and not MISSING.search(obs.observation)
                and not CHANGE.search(re.sub(r'\b(?:seated|sitting|upright|rises?|standing|stood|gets? up)\b',
                                             '',obs.observation,flags=re.I)))


def same_view(reference, current):
    """Allow a global exposure step only if the spatial detail still matches."""
    delta=current-reference
    if np.abs(delta).mean()<=28:
        return True
    # A camera adjusting to a white page or a bright window can shift
    # most pixels together. A cut or a large local change must still win.
    shift=np.median(delta,axis=(0,1))
    if abs(shift).max()>64 or reference.std()<12 or current.std()<12:
        return False
    return matches(reference,current-np.rint(shift).astype(np.int16))


def stationary_low_sequence(last,old,obs,times,images):
    """Check a claimed low-to-low motion against actual overlapping frames.

    Only resolve contradictory geometry after an answered, sustained seat.
    A change in any local region, loss of the anchor, or a different danger
    lets the ordinary incident path decide. Never compare just the endpoints.
    """
    if (not last or not old or old.missing or not old.seated or old.surface!='floor'
            or last['position']!='seated' or last['support']!='floor' or last['reviews']<3
            or last['incident']!=old.incident or obs.kind not in ('fall','other')
            or obs.action!='check_in' or obs.loss_of_support is not True
            or obs.concern not in ('Possible safety concern','fall','safety concern')
            or len(images)!=len(times) or len(times)<4 or times[-1]-times[0]<1.4
            or abs(times[0]-old.captured)>.05 or max(b-a for a,b in zip(times,times[1:]))>.8):
        return False
    words=re.findall(r'\w+',obs.observation.casefold())
    if (words.count('person')!=1 or 'slumped' in words or LYING.search(obs.observation)
            or BED.search(obs.observation) or SUPPORT.search(obs.observation)
            or not SEATED.intersection(words)):
        return False
    # A fresh/distinct decision is never dismissed for a generic seat. The
    # only possible contradiction is a change between two names for a low
    # posture, or claimed travel across the frame ending in that posture.
    low_labels=SEATED.intersection(words)
    if len(low_labels)<2 and not (obs.relation=='unknown' and 'low' in words
                                  and 'ending' in words and 'position' in words):
        return False
    if not set(words)<=STATIC_WORDS | REST_DESCRIPTORS | DETAILS | {
            'to','from','moves','moving','shifting','then','be','or','out','ending','quickly'}:
        return False
    if np.abs(grid(images[0])-old.pixels).max()>3:
        return False
    # Require a textured, overlapping anchor and effectively stationary
    # frames at a finer resolution than the long-lived thumbnail.
    def detail(im):
        return np.asarray(im.convert('RGB').resize((160,90),Image.Resampling.BOX),dtype=np.int16)
    anchor=detail(images[0])
    if anchor.std()<12:
        return False
    for im in images[1:]:
        diff=np.abs(detail(im)-anchor)
        if diff.mean()>2 or diff.max()>16:
            return False
    return True


def unchanged_position(last, obs, times, images, old):
    if (not last or (last['position'],last['support'])!=position(obs)
            or obs.action not in ('soft','check_in','monitor')
            or obs.kind not in ('fall','other') or obs.loss_of_support is None
            or obs.concern not in ('Possible safety concern','fall','safety concern')
            or obs.relation=='distinct' or len(images)<2):
        return False
    # Never infer the absence of danger from the person's location alone.
    words=re.findall(r'\w+',PASSIVE_OBJECT.sub('',obs.observation.casefold()))
    if sum(words.count(w) for w in ('person','man','woman','he','she'))!=1:
        return False
    allowed=STATIC_WORDS | REST_DESCRIPTORS | DETAILS
    if obs.loss_of_support:
        # A model sometimes emits a transition bit on *unchanged* frames.
        # Never veto any observed descent. Only a contradictory, posture-only
        # report with near-identical pixels throughout can pass this path.
        if (not old or old.missing or last['reviews']<3 or old.incident!=last['incident']
                or obs.relation!='unknown' or last['position']!='seated'
                or len(images)<3 or times[-1]-times[0]<.8 or times[0]-old.captured>1
                or max(b-a for a,b in zip(times,times[1:]))>1):
            return False
        if not set(words)<=allowed | {'from','to','moves','moving','shifting','then','be','or'}:
            return False
        for image in images:
            delta=np.abs(grid(image)-old.pixels)
            if delta.mean()>3 or delta.max()>16:
                return False
        return True
    if not set(words)<=allowed or 'slumped' in words:
        return False
    if obs.relation=='same' and obs.new_event is False:
        # Allow local hand and head movement. A cut to a different room or
        # a large change of view is not evidence of continuous observation.
        if old and old.incident==last['incident']:
            if old.missing:
                return False
            if any(not same_view(old.pixels,grid(im)) for im in images):
                return False
        return True
    # The model defaults to unknown/new if it lacks context. Require a
    # sustained history AND matching views before accepting that ambiguity.
    return bool(last['reviews']>=3 and old and not old.missing
                and old.incident==last['incident']
                and all(matches(old.pixels,registered(old.pixels,grid(im))) for im in images))


def static_description(text):
    words=text.lower().strip().rstrip('.').split()
    return words.count('person')==1 and set(words)<=STATIC_WORDS


def contradicts_static_view(old, obs, times, images):
    """A transition flag with a posture-only caption needs evidence of movement.

    Only a previously confirmed, repeatedly observed rest can qualify. A real
    drop, ambiguous image, new hazard, or motion at any point wins immediately.
    """
    if (old.confirmations<2 or obs.loss_of_support is not True or obs.relation!='unknown'
            or obs.action!='check_in' or obs.kind not in ('other','fall')
            or len(images)<3 or times[-1]-times[0]<.8
            or max(b-a for a,b in zip(times,times[1:]))>1
            or not DOWN.search(obs.observation) or MISSING.search(obs.observation)
            or CHANGE.search(obs.observation)
            or not static_description(obs.observation)):
        return False
    for im in images:
        change=np.abs(grid(im)-old.pixels)
        if change.mean()>3 or change.max()>16:
            return False
    return True


def assess_video(controller, obs, times, images, prior):
    """Called under the incident lock. Bind late decisions to the original review."""
    start, end = times[0], times[-1]
    if controller.last_disabled_at is not None and end<=controller.last_disabled_at:
        # This job began before a pause. Never revive it in the new session.
        controller.last_disposition='review_before_pause'
        return None,'unknown'
    resolved=controller.acknowledged_context(start,end,times) or {}
    compared=resolved.get('id') if resolved.get('id')==prior.get('id') else None
    relation=obs.relation if compared and prior.get('state')=='resolved' else 'unknown'
    old=controller.rest_view
    incident=controller.incident
    support=surface(obs)
    last=cleared_position(controller,incident or {},times)
    if not last or last['incident']!=prior.get('id'):
        last=None
    pose,where=position(obs)
    controller.see(end,*down_or_up(obs))
    descent=bool(last and last['position']=='seated' and pose=='lying')
    displaced=bool(last and where and last['support'] and last['support']!=where)
    stale=controller.cleared_through is not None and end<=controller.cleared_through
    linked=bool(old and old.current(incident,times) and old.incident==prior.get('id')
                and controller.health!='assessment failed')
    # A clear reply may arrive while the GPU is still reviewing this same
    # incident. The live controller, not the older prompt, owns resolution.
    # Only matching images can carry it forward. Never trust an old "same".
    # An empty room during a pan is often labelled "environment" even
    # when the observer explicitly chose monitor. A hazard still wins.
    matching,static_low=False,False
    if linked and support==old.surface and obs.relation!='distinct':
        matching,static_low=rest_evidence(old,obs,images)
    conflict=linked and support==old.surface and contradicts_static_view(old,obs,times,images)
    # Even identical frames cannot transfer an answer between people.
    other_person=bool(re.search(r'\b(?:(?:another|second|different|new) (?:person|man|woman)|people|persons)\b',
                                obs.observation,re.I))
    risky=bool(other_person or (obs.loss_of_support is not False and not conflict) or obs.action=='alert' or
               (obs.kind in ('environment','interaction') and obs.action!='monitor')
               or (CHANGE.search(obs.observation) and not static_low))
    # Never let a contradictory "same" label hide movement or a different hazard.
    if risky or (old and obs.action in ('soft','check_in') and support!=old.surface):
        relation='distinct'
    # An ordinary monitor frame used to erase the previous all-clear. When
    # the model explicitly reports the same position and no new hazard,
    # hands, facial movement and a shifting head camera need not match pixels.
    continued=unchanged_position(last,obs,times,images,old if linked else None)
    recovery=not stale and supported_recovery(last,obs,times,images,prior,incident)
    if recovery:
        continued=True
    if not continued and linked and not (descent or displaced or stale):
        continued=stationary_low_sequence(last,old,obs,times,images)
    if descent or displaced:
        relation='distinct'
    if other_person:
        continued=recovery=False
    verified=(continued or (matching and not risky)) and not (descent or displaced)
    if verified:
        compared=incident['id']
        relation='same'
    # Continuity of an answered rest has its own evidence. A packet gap or
    # a monitor-only frame can retire the generic acknowledgment. Reconnect
    # it only after a matching visual review of this same answered episode.
    # A new transition or change of support must still start a new episode.
    renew=bool(verified and not stale and obs.relation=='same' and not obs.new_event
               and obs.loss_of_support is False and prior.get('state')=='resolved')
    assessment=obs.assessment()
    # Protect a new downward transition described by the VLM even if its
    # action tag conflicts with the final posture. This never applies to rising.
    if descent and assessment.verdict=='no_event' and obs.kind in ('fall','other'):
        assessment=assessment.model_copy(update=dict(verdict='possible',new_event=True,hazard='fall'))
    controller.assess(assessment,start,end,reviewed_incident=compared,
                      relation=relation,verified_rest=verified)
    if controller.enabled and (not stale or (incident and end>=incident['start']
                               and prior.get('id')==incident['id'])):
        remember_position(controller,obs,end,controller.incident or {},
                          verified_support=last['support'] if continued else None)
        if (recovery and controller.incident is incident and incident['state']=='resolved'
                and controller.posture_log[-1]['last']==end):
            if pose=='upright':
                # Preserve the answer for this rise only. No subsequent
                # low pose can inherit it, even if the model says "same".
                controller.rest_view=None
                incident['continuation_ended_at']=end
                controller.last_disposition='returned_upright'
                return compared,relation
            controller.posture_log[-1]['confirmed_recovery']=True
            controller.last_disposition='confirmed_recovery'
    if stale:
        # An in-flight view can show the same rest through the instant of
        # the reply. Preserve that capture time for the next review, without
        # replaying the check, replacing the image or extending a blind gap.
        if verified:
            old.captured=max(old.captured,end)
        elif (linked and support==old.surface and obs.person_down is True
              and obs.kind in ('fall','other') and obs.action=='check_in'
              and obs.loss_of_support is False and not MISSING.search(obs.observation)):
            # A late batch may show where the person was at the instant
            # they replied. Anchor the next comparison to that final view.
            controller.rest_view=RestView(old.incident,support,end,grid(images[-1]))
        return compared,relation
    current=controller.incident
    if continued:
        controller.rest_view=RestView(current['id'],support or last['support'],end,grid(images[-1]),
            confirmations=last['reviews'],seated=pose=='seated')
        current.pop('continuation_ended_at',None)
        return compared,relation
    if renew and current is incident and current['state']=='resolved':
        current.pop('continuation_ended_at',None)
    if not controller.enabled or not current or current.get('simulated'):
        controller.rest_view=None
    elif (support and current.get('state')=='checking'
          and current.get('hazard') in ('fall','safety concern')):
        controller.rest_view=RestView(current['id'],support,end,grid(images[-1]),seated=floor_seat(obs))
    elif linked and not risky and current['id']==old.incident and support==old.surface and (
            verified or controller.last_disposition=='acknowledged_continuing_activity'
            or (obs.action=='monitor' and obs.relation=='same')):
        controller.rest_view=RestView(old.incident,support,end,grid(images[-1]),
                                      confirmations=old.confirmations+1 if verified else 0,
                                      seated=floor_seat(obs))
    elif (linked and not risky and not old.missing and old.confirmations>=2
          and obs.action=='monitor' and not MISSING.search(obs.observation)
          and re.search(r'\b(no changes?|unchanged)\b',obs.observation,re.I)
          and all(np.abs(grid(im)-old.pixels).max()<=16 for im in images)):
        # One uneventful summary is not evidence that the person left.
        # Keep the old timestamp so a succession of blank views still expires.
        pass
    elif (old and old.incident==current['id'] and not old.missing
          and (linked or current.get('state')=='checking') and not risky
          and obs.action in ('monitor','view_uncertain')
          and (MISSING.search(obs.observation) or
               (support is None and all(matches(old.pixels,grid(im)) for im in images)))):
        # A single edge-of-frame miss can occur while the reply is in
        # flight. Reacquisition still needs matching pixels and no descent.
        old.missing=True
    else:
        controller.rest_view=None
    return compared,relation
