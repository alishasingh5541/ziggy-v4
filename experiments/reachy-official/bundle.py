"""Prepare private, self-contained binaries for the dedicated Mac account.

Never transfer user data, recordings, keys, shell entry points or the global model cache.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path
import tempfile
import hashlib
import sys

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[1]
SOURCE=REPO/'vlm'
KIT=Path.home()/'Library/Application Support/Native Ziggy Installer'
SITE=Path('lib/python3.12/site-packages')
FILES=('voice_commands.py','speech_options.py','reminder_changes.py','session_controls.py','client.py','gemma_stream.py','intent_router.py','page_reader.py','document_camera.py','local_questions.py','home_actions.py','local_voice.py','local_speech.swift',
       'dashboard.py','dashboard.html','observe.py','services.py','follow.py','onboard.py','front_clearance.py','run.py','check.py','preflight.py',
       'wired_video.py','camera_health.py','monitoring_gaps.py','status_voice.py','spoken_messages.py','speaking.py','private_reminders.py','room_search.py','medication.py','wake_recovery.py','wake_agent.swift',
       'speech-versions.txt','app-versions.txt')
UI_FILES=('index.html','app.py','care_profile.py','reminder_schedule.py','rest_continuity.py','safety.py',
          'cosmos_safety.py','document_reading.py','read_document.swift','gemini_fallback.py')
LOGIN_MODELS={'vision':'gemma12','conversation':'gemma12','recognizer':'whisper'}


def payload():
    # Build from source only. Do not ship a live session, user profile or voice standby flag.
    files={'official/'+name:HERE/name for name in FILES}
    files.update({'vlm/'+name:SOURCE/name for name in UI_FILES})
    for f in SOURCE.iterdir():
        if f.is_file() and not f.is_symlink() and (f.suffix in ('.py','.swift') or f.name in
                ('asr-model.json','physical-policy.txt','dataset_examples.json')):
            files['vlm/'+f.name]=f
    spec=json.loads((SOURCE/'models.json').read_text())
    snap=SOURCE/spec['gemma12']['local_path']
    spec['gemma12']['local_path']='models/gemma12'
    settings={'vlm/models.json':json.dumps(spec).encode(),
              'official/.runtime/model-choice.json':json.dumps(LOGIN_MODELS).encode()}
    hashes={name:hashlib.sha256(src.read_bytes()).hexdigest() for name,src in files.items()}
    hashes.update({name:hashlib.sha256(data).hexdigest() for name,data in settings.items()})
    version=hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()[:14]
    return files,settings,snap,dict(version=version,files=hashes)


def clone(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    subprocess.run(['/bin/cp','-cR',str(src),str(dst)],check=True)


def environment(src,dst,python):
    clone(src/SITE,dst/SITE)
    (dst/'bin').mkdir()
    (dst/'pyvenv.cfg').write_text('include-system-site-packages = false\nversion = 3.12\n')
    for name in ('python','python3','python3.12'):
        (dst/'bin'/name).symlink_to(os.path.relpath(python,dst/'bin'))


def prepare():
    os.umask(0o077)
    KIT.mkdir(exist_ok=True,parents=True,mode=0o700)
    files,settings,snap,manifest=payload()
    version=manifest['version']
    final=KIT/version
    if final.exists():return final
    with tempfile.TemporaryDirectory(dir=KIT) as folder:
        build=Path(folder)/version
        official=build/'official'
        vlm=build/'vlm'
        official.mkdir(parents=True)
        for name,path in files.items():
            clone(path,build/name)
        for name,data in settings.items():
            (build/name).parent.mkdir(parents=True,exist_ok=True)
            (build/name).write_bytes(data)
        (official/'login.json').write_text(json.dumps(manifest))
        for name in ('torch','nltk_data'):
            clone(HERE/'.runtime'/name,official/'.runtime'/name)
        clone(SOURCE/'.runtime/python',vlm/'.runtime/python')
        python=vlm/'.runtime/python/bin/python3.12'
        for env in ('.venv','client-env'):
            environment(HERE/env,official/env,python)
        environment(SOURCE/'.venv',vlm/'.venv',python)
        clone(SOURCE/'native_voice',vlm/'native_voice')
        for name in ('parakeet','silero','qwen_voice'):
            clone(SOURCE/'models/native'/name,vlm/'models/native'/name)
        from session_controls import whisper_path
        whisper=whisper_path()
        if not whisper:raise RuntimeError('Missing pinned offline Whisper snapshot')
        for name in ('config.json','weights.npz'):
            clone((whisper/name).resolve(strict=True),vlm/'models/native/whisper'/name)
        for f in snap.iterdir():
            if f.suffix in ('.json','.safetensors','.jinja','.txt','.model','.tiktoken','.npz'):
                clone(f.resolve(strict=True),vlm/'models/gemma12'/f.name)
        for cache in list(build.rglob('__pycache__')):
            shutil.rmtree(cache)
        for base,dirs,files in os.walk(build):
            for name in dirs+files:
                f=Path(base)/name
                if f.is_symlink() and (os.readlink(f).startswith('/') or not f.resolve(strict=True).is_relative_to(build)):
                    raise RuntimeError('Unportable link '+str(f.relative_to(build)))
                if (name in ('gemini-config.json','care-profile.json','safety-incidents.json','.env','token')
                        or name.startswith('care-profile.')):
                    raise RuntimeError('Private file in kit '+str(f.relative_to(build)))
        build.rename(final)
    return final


if __name__=='__main__':
    output=prepare()
    print('Prepared',output.name,flush=True)
    subprocess.run([output/'vlm/.venv/bin/python','-Bs',output/'official/preflight.py'],check=True)
