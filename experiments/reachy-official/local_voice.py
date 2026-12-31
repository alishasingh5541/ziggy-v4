"""A persistent, offline macOS voice, with a separate fallback for login or a failed worker."""
import atexit
import hashlib
import json
import os
from pathlib import Path
import re
import select
import struct
import subprocess
import tempfile
import threading
import time

VOICES={'en':('Samantha','en-US'), 'es':('Mónica','es-ES'), 'hi':('Lekha','hi-IN')}
SOURCE=Path(__file__).with_name('local_speech.swift')


def speech_segments(text, limit=145):
    """Keep long readings out of a single macOS write, which can end mid-page.

    Prefer a sentence boundary, otherwise a whole word. Keep numbers, dates
    and identifiers intact. The same voice and playback turn serve all parts.
    """
    remaining=text.strip()
    while len(remaining)>limit:
        window=remaining[:limit+1]
        breaks=list(re.finditer(r'(?<=[.!?…])\s+',window))
        end=breaks[-1].start() if breaks else window.rfind(' ')
        if end<=0:
            end=remaining.find(' ')
            if end<0:
                break
        yield remaining[:end]
        remaining=remaining[end:].lstrip()
    if remaining:
        yield remaining


def executable():
    folder=Path.home()/'Library/Caches/ZiggyCompanion'
    target=folder/('voice-'+hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:20])
    if not target.exists():
        folder.mkdir(parents=True,exist_ok=True,mode=0o700)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            built=Path(tmp)/'voice'
            subprocess.run(['/usr/bin/swiftc','-O',str(SOURCE),'-o',str(built)],
                           check=True,timeout=45,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            os.replace(built,target)
    return target


def take(stream, count, deadline):
    out=bytearray()
    while len(out)<count:
        if not select.select([stream],[],[],max(0, deadline-time.monotonic()))[0]:
            raise TimeoutError('Speech synthesis timed out')
        part=os.read(stream.fileno(),count-len(out))
        if not part:
            raise EOFError('Speech process stopped')
        out.extend(part)
    return bytes(out)


class Voice:
    def __init__(self):
        self.lock=threading.Lock()
        self.process=None
        self.retry=0.

    def close(self):
        p,self.process=self.process,None
        if p is None:
            return
        p.stdin.close()
        try:
            p.wait(timeout=.3)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        p.stdout.close()

    def render(self, text, locale):
        from speaking import pace
        name,language=VOICES.get(locale[:2],VOICES['en'])
        with self.lock:
            if time.monotonic()<self.retry:
                return None
            try:
                if self.process is None:
                    self.process=subprocess.Popen([executable()],stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0)
                p=self.process
                request=json.dumps(dict(name=name,language=language,text=text,rate=pace()),ensure_ascii=False)
                message=memoryview((request+'\n').encode())
                while message:
                    written=p.stdin.write(message)
                    if not written: raise EOFError()
                    message=message[written:]
                deadline=time.monotonic()+5
                size=struct.unpack('<I',take(p.stdout,4,deadline))[0]
                if size%2 or size>32_000*300:
                    raise ValueError('Invalid speech buffer')
                return take(p.stdout,size,deadline) if size else None
            except (OSError,subprocess.SubprocessError,ValueError,EOFError):
                self.close()
                self.retry=time.monotonic()+45
                return None


voice=Voice()
atexit.register(voice.close)
