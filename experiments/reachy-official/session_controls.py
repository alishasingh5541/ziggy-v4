"""Mac-only model choices and an idle wake page. No camera in the idle process."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE=Path(__file__).resolve().parent
LOCAL=HERE/'.runtime'
VLM=(HERE.parents[1] if HERE.parent.name=='experiments' else HERE.parent)/'vlm'
DEFAULT={'vision':'gemma12','conversation':'gemma12'}
NAMES={'gemma12':'Gemma 4 12B','cosmos':'Cosmos Reason1 7B','balanced':'Qwen3.5 9B',
       'live':'Qwen2.5 VL 7B','deep':'Qwen2.5 VL 32B'}


def paths():
    """Resolve pinned local snapshots in this installation without invoking Hub downloads."""
    specs=json.loads((VLM/'models.json').read_text())
    result={}
    for key,spec in specs.items():
        if key not in NAMES:
            continue
        snapshot=VLM/'models/huggingface/hub'/('models--'+spec['repo'].replace('/','--'))/'snapshots'/spec['revision']
        root=(VLM/spec['local_path']).resolve() if 'local_path' in spec else snapshot
        if not (root/'config.json').is_file():
            continue
        shards=list(root.glob('model-?????-of-?????.safetensors'))
        if ((root/'model.safetensors').is_file() or
                (shards and all((root/f'model-{i:05}-of-{len(shards):05}.safetensors').is_file()
                                for i in range(1,len(shards)+1)))):
            result[key]=root
    return result


def whisper_path():
    bundled=VLM/'models/native/whisper'
    try:
        spec=json.loads((VLM/'asr-model.json').read_text())
        cached=VLM/'models/huggingface/hub'/('models--'+spec['repo'].replace('/','--'))/'snapshots'/spec['revision']
        for root in (bundled,cached):
            if (root/'config.json').is_file() and (root/'weights.npz').is_file():
                return root
    except (OSError,ValueError,KeyError):
        pass
    return None


def recognizers():
    options={'parakeet':'Parakeet v3 · English, Spanish + more'}
    if whisper_path():
        options.update(whisper='Whisper Small · Auto, including Hindi',whisper_hi='Whisper Small · Hindi')
    return options


def choices():
    available=paths()
    return {role:{key:name+' · 4-bit' for key,name in NAMES.items()
                  if key in available and (role=='vision' or key in ('gemma12','balanced','live'))}
            for role in DEFAULT} | {'recognizer':recognizers()}


def validate(selection):
    allowed=choices()
    if not isinstance(selection,dict) or any(not isinstance(selection.get(k),str)
           or selection[k] not in allowed[k] for k in DEFAULT):
        raise ValueError('Select locally installed models')
    result={k:selection[k] for k in DEFAULT}
    if 'recognizer' in selection:
        key=selection['recognizer']
        if not isinstance(key,str) or key not in allowed['recognizer']:
            raise ValueError('Select a local speech recognizer')
        result['recognizer']=key
    return result


def fallback(selection, tried):
    """What to try after a session failed before its greeting, or None.

    The two models fall back first. The recognizer decides which languages
    are understood, so it is given up last, only as a stand-in that gets
    fall checks and reminders running, and it is never saved as a choice.
    Returns (step, selection).
    """
    if any(selection.get(k)!=v for k,v in DEFAULT.items()) and 'models' not in tried:
        return 'models', {**selection, **DEFAULT}
    if selection.get('recognizer','parakeet')!='parakeet' and 'recognizer' not in tried:
        return 'recognizer', {**selection, 'recognizer':'parakeet'}
    return None


def current():
    return {k:os.environ.get('ZIGGY_'+k.upper(),v) for k,v in DEFAULT.items()} | {
        'recognizer':os.environ.get('ZIGGY_RECOGNIZER','parakeet')}


def saved():
    try:
        return validate(json.loads((LOCAL/'model-choice.json').read_text()))
    except (ValueError,OSError):
        return DEFAULT.copy()


def save(name,data):
    f=LOCAL/name
    tmp=f.with_suffix('.tmp')
    tmp.write_text(json.dumps(data))
    tmp.chmod(0o600)
    tmp.replace(f)


def notify(kind,selection,muted,paused,rested=False):
    # A single-use request goes only to this child's own launcher.
    save(f'next-{os.getpid()}.json',dict(kind=kind,models=selection,
        muted=muted,paused=paused,rested=rested))


def collect(pid):
    f=LOCAL/f'next-{pid}.json'
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text())
    finally:
        f.unlink(missing_ok=True)


def standby(stop,rested,port=8770,ready=None):
    """Keep only an explicit local wake control until the user chooses to resume."""
    import threading
    wake=threading.Event()
    class Page(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def trusted(self):
            return self.headers.get('Host') in (f'localhost:{port}',f'127.0.0.1:{port}')
        def do_GET(self):
            if not self.trusted() or self.path not in ('/','/record-room'):
                return self.send_error(404)
            title='Reachy is asleep' if rested else 'Ziggy is paused. Head position unconfirmed.'
            page="""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Native Ziggy V3 · Sleep</title>
<style>body{font:18px/1.55 system-ui;background:#f4f7f3;color:#19382c;margin:auto;max-width:32rem;padding:10vh 1.5rem}
button{border:none;background:#236148;color:#fff;font:inherit;border-radius:.6rem;padding:.7rem 1.4rem;cursor:pointer}</style>
<main><strong>NATIVE ZIGGY</strong><h1>__TITLE__</h1>
<p>Ziggy has disconnected from Reachy. Conversation, camera checks and reminders are off until you wake it.</p>
<button>Wake Reachy</button><p role="status"></p></main>
<script>
const button=document.querySelector("button"), note=document.querySelector('[role=status]');
button.onclick=async()=>{
 button.disabled=true
 try{
   const r=await fetch('/wake',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})
   if(!r.ok)throw Error()
   note.textContent='Starting Ziggy. The dashboard will reopen when ready.'
 }catch{button.disabled=false;note.textContent='Please retry.'}
}
setInterval(async()=>{try{const r=await fetch('/record-room',{cache:'no-store'});if(r.ok&&!r.headers.has('X-Ziggy-Sleep'))location.replace('/record-room')}catch{}},1800)
</script></html>""".replace('__TITLE__',title).encode()
            self.send_response(200)
            self.send_header('Content-Type','text/html;charset=utf-8')
            self.send_header('Content-Length',str(len(page)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('X-Ziggy-Sleep','1')
            self.end_headers()
            self.wfile.write(page)
        def do_POST(self):
            if (self.path!='/wake' or not self.trusted()
                or self.headers.get('Origin')!='http://'+self.headers.get('Host','')
                or self.headers.get_content_type()!='application/json'):
                return self.send_error(403)
            self.send_response(204)
            self.end_headers()
            wake.set()
    with ThreadingHTTPServer(('127.0.0.1',port),Page) as http:
        port=http.server_port
        http.timeout=.25
        if ready:ready.set()
        while not stop.is_set() and not wake.is_set():
            http.handle_request()
