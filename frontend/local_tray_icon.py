"""One notification-area icon with an anonymous pipe tied to its owning desktop."""
from subprocess import CREATE_NO_WINDOW, PIPE, Popen
from threading import Condition, Lock, Thread
from local_tray_window import EgoWindow

class WindowsIcon:
    def __init__(self,folder,enabled,action):
        self.workspace=EgoWindow()
        self.window=self.workspace.act
        self.changed=Condition()
        self.sending=Lock()
        self._enabled=None
        self.child=Popen([folder/"SCIAutoTray.exe",folder/"SCIAutoTray.ico","on" if enabled else "off"],
                         stdin=PIPE,stdout=PIPE,text=True,encoding="utf8",creationflags=CREATE_NO_WINDOW)
        self.reader=Thread(target=self.listen,args=(action,),daemon=True)
        self.reader.start()
        try:
            self.wait(enabled)
        except BaseException:
            self.close()
            raise

    @property
    def enabled(self):
        return self._enabled if self.child.poll() is None else None

    def wait(self,enabled):
        with self.changed:
            if not self.changed.wait_for(lambda:self.enabled is enabled or self.child.poll() is not None,5):
                raise TimeoutError("系统托盘未确认操作")
            if self.enabled is not enabled:
                raise RuntimeError("系统托盘已退出")

    def listen(self,action):
        try:
            for line in self.child.stdout:
                item=line.strip()
                if item in ("on","off"):
                    with self.changed:
                        self._enabled=item=="on"
                        self.changed.notify_all()
                elif item in ("show","quit"):
                    action(item)
        finally:
            with self.changed:
                self.changed.notify_all()

    def enable(self,enabled):
        with self.sending:
            self.child.stdin.write("on\n" if enabled else "off\n")
            self.child.stdin.flush()
            self.wait(enabled)

    def close(self):
        self.child.stdin.close()
        self.child.wait(8)
        self.reader.join(3)
        self.child.stdout.close()
