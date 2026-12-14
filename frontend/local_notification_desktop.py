"""Deliver and open only the current user's recorded completion notifications."""
from functools import partial
import os
from pathlib import Path
import subprocess
from threading import Event, Thread
import time
from urllib.parse import urlsplit, urlunsplit

if os.name == "nt":
    import msvcrt
else:
    import fcntl as _fcntl

from local_notification import NotificationStore, verified_status
from local_notification_registration import active, private_state
from workbench.identity import current_process, current_sid
from local_notification_foreground import ego_foreground

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Desktop:
    def __init__(self, root, product, library):
        self.exe = product / "release" / "SCIAutoNotify.exe"
        self.folder = private_state(root)
        self.library = library
        self.store = NotificationStore(self.folder / "notices.sqlite")
        self.check = partial(verified_status, library)
        self.lock = None
        self.stop = Event()
        self.worker = None

    def publish(self, project, chat, job, status):
        if not self.library.preferences()["notifications"]:
            raise PermissionError("任务通知已停用")
        event = dict(project=project, chat=chat, job=job, status=status)
        try:
            token = self.store.publish(event, self.check, self.send)
        except subprocess.SubprocessError as error:
            if isinstance(error, subprocess.CalledProcessError) and error.returncode == 3:
                self.store.failure(job, "windows_notifications_disabled")
                return {"submitted": False, "reason": "windows_notifications_disabled"}
            self.store.failure(job, type(error).__name__)
            return {"submitted": False}
        with self.store.transaction() as db:
            delivered, = db.execute("SELECT delivered FROM notices WHERE token=?", (token,)).fetchone()
        return {"submitted": True} if delivered else {"submitted": False, "reason": "pending"}

    def send(self, token, status):
        subprocess.run([self.exe, "--publish", token, status], check=True, timeout=15, creationflags=_NO_WINDOW)

    def acquire(self):
        handle = (self.folder / "desktop.lock").open("a+b")
        try:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                _fcntl.flock(handle.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self.lock = handle
        self.store.set_owner(current_process())
        return True

    def receive(self, token, may_start=lambda: True):
        click = self.store.enqueue(token)
        try:
            self.store.target(token, self.check)
        except (KeyError, OSError, ValueError):
            self.store.finish(click, "rejected")
            raise
        until = time.monotonic() + 75
        while time.monotonic() < until:
            with self.store.transaction() as db:
                outcome, = db.execute("SELECT outcome FROM clicks WHERE id=?", (click,)).fetchone()
            if outcome != "pending":
                if not outcome.startswith("opened:"):
                    raise PermissionError("此通知的工程会话当前不可打开")
                return False
            if may_start() and self.acquire():
                return True
            time.sleep(.18)
        raise TimeoutError("原 SCIAuto 窗口未响应此通知")

    def start(self, url):
        self.worker = Thread(target=self.listen, args=(url,), daemon=True)
        self.worker.start()

    def listen(self, url):
        cursor = 0
        while not self.stop.wait(.18):
            cursor = self.background_completions(cursor)
            item = self.store.next_click()
            if item is not None:
                self.open_click(item, url)

    def background_completions(self, cursor):
        serial, events = self.library.live.completions(current_sid(), cursor)
        if events and not ego_foreground():
            for _, _, project, chat, job, status in events:
                try:
                    self.publish(project, chat, job, status)
                except (OSError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
                    self.store.failure(job, type(error).__name__)
        return serial

    def open_click(self, item, url):
        try:
            target = self.store.target(item["token"], self.check)
            parts = urlsplit(url)
            path = "/project/{project}/chat/{chat}".format(**target)
            from local_server import open_ego
            space = open_ego(urlunsplit(parts._replace(path=path)), receipt=True)
            outcome = "opened:" + str(space)
        except Exception as error:
            outcome = "failed:" + type(error).__name__
        self.store.finish(item["id"], outcome)

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join()
        if self.lock:
            self.lock.close()


def for_install(root, product, library, bound_library):
    if os.name != "nt":
        return None
    exe = product / "release" / "SCIAutoNotify.exe"
    if library.root != bound_library.resolve() or library.explicit or not exe.is_file() or not active(exe):
        return None
    return Desktop(root, product, library)
