"""Thread-safe cooperative run control shared by the GUI and ADB worker."""
import threading
import time

class Stopped(Exception):
    pass

class RunControl:
    def __init__(self, notify=None):
        self.condition = threading.Condition()
        self.paused = False
        self.stopped = False
        self.paused_at = None
        self.paused_total = 0.0
        self.notify = notify or (lambda state: None)

    def clock(self):
        with self.condition:
            now = time.monotonic()
            return now - self.paused_total - (now-self.paused_at if self.paused_at is not None else 0)

    def pause(self):
        with self.condition:
            if not self.paused and not self.stopped:
                self.paused = True
                self.paused_at = time.monotonic()

    def resume(self):
        with self.condition:
            if self.paused:
                self.paused_total += time.monotonic()-self.paused_at
                self.paused_at = None
                self.paused = False
                self.condition.notify_all()

    def stop(self):
        with self.condition:
            self.stopped = True
            self.condition.notify_all()

    def checkpoint(self):
        with self.condition:
            announced = False
            while self.paused and not self.stopped:
                if not announced:
                    self.notify('paused')
                    announced = True
                self.condition.wait(0.1)
            if self.stopped:
                raise Stopped('已结束，不再执行手机操作。')
            if announced:
                self.notify('running')
