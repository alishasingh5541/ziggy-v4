"""Track fresh images separately from completed visual decisions (monotonic seconds)."""
import threading
import time

GAP = 2.
WARN_AFTER = 5.
SPOKEN_WARNING = "I’m having trouble with my camera. I may miss a fall. I’m trying to reconnect."
SPOKEN_WARNINGS = {
    'es': "Tengo un problema con la cámara. Puede que no vea una caída. Estoy intentando reconectarla.",
    'hi': "मेरे कैमरे में दिक्कत आ रही है। हो सकता है कि मैं गिरना न देख पाऊँ। मैं दोबारा जोड़ने की कोशिश कर रहा हूँ।",
}


def spoken_warning(locale):
    """The camera warning in the person's saved language. English otherwise."""
    return SPOKEN_WARNINGS.get((locale or '')[:2], SPOKEN_WARNING)


class CameraHealth:
    def __init__(self, paused=False, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.losses = 0
        self.generation = 0
        self.reset(paused)

    def reset(self, paused):
        with self.lock:
            self.generation += 1
            self.paused = paused
            self.started = self.clock()
            self.last = self.lost_at = self.recovered_at = None
            self.awaiting_review = self.warned = self.backup = False

    def _check(self, now):
        previous = self.last if self.last is not None else self.started
        if not self.paused and now - previous >= GAP and self.lost_at is None:
            self.losses += 1
            self.lost_at = previous
            self.awaiting_review = True
            self.recovered_at = None

    def frame(self, stamp, generation, backup=False):
        with self.lock:
            if (self.paused or generation != self.generation or stamp < self.started or
                    (self.last is not None and stamp <= self.last)):
                return False
            self._check(stamp)
            if self.lost_at is not None or (backup and not self.backup):
                self.awaiting_review = True
                self.recovered_at = stamp
                self.lost_at = None
            self.backup = backup
            self.last = stamp
            return True

    def reviewed(self, first_frame):
        with self.lock:
            if self.recovered_at is not None and first_frame >= self.recovered_at:
                self.awaiting_review = self.warned = False
                self.recovered_at = None

    def snapshot(self):
        with self.lock:
            now = self.clock()
            self._check(now)
            if self.paused:
                state = 'paused'
            elif self.lost_at is not None:
                state = 'interrupted'
            elif self.awaiting_review:
                state = 'checking'
            elif self.last is None:
                state = 'starting'
            else:
                state = 'live'
            return dict(state=state, losses=self.losses, backup=self.backup,
                        age=None if self.last is None else round(max(0,now-self.last),2))

    def warning_due(self):
        with self.lock:
            now = self.clock()
            self._check(now)
            return self.lost_at is not None and now - self.lost_at >= WARN_AFTER and not self.warned

    def warned_once(self, generation):
        with self.lock:
            if self.generation == generation and self.awaiting_review:
                self.warned = True
