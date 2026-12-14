"""Bound server threads before dispatch and apply absolute socket read deadlines."""
import io
import time
from threading import BoundedSemaphore


class SlotLimited:
    max_handlers = 32

    def __init__(self,*args,**kwargs):
        self.slots = BoundedSemaphore(self.max_handlers)
        super().__init__(*args,**kwargs)

    def process_request(self,request,address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request,address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self,request,address):
        try:
            super().process_request_thread(request,address)
        finally:
            self.slots.release()


class Inbound(io.RawIOBase):
    """Apply a single monotonic deadline across all reads of a request phase."""
    def __init__(self, sock):
        super().__init__()
        self.sock = sock
        self.original_timeout = sock.gettimeout()
        self.deadline = None

    def readable(self):
        return True

    def arm(self, seconds):
        self.deadline = time.monotonic() + seconds

    def remaining(self):
        if self.deadline is not None:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("本地请求读取超时")
            return remaining
        return self.original_timeout

    def readinto(self, target):
        self.sock.settimeout(self.remaining())
        size = self.sock.recv_into(target)
        self.remaining()
        return size

    def finish_phase(self):
        self.remaining()
        self.deadline = None
        self.sock.settimeout(self.original_timeout)
