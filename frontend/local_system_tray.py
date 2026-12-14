"""Keep the installed desktop, its private ego window, and its tray on the same lifetime."""
import re
import secrets
from threading import Event, RLock
from urllib.parse import urlsplit, urlunsplit

def session_path(value):
    if not isinstance(value,str):
        return None
    return value if re.fullmatch(r"/(?:project/[0-9a-f]{32}(?:/chat/[0-9a-f]{32})?|hosts|images|lab)?",value) else None

class TrayController:
    def __init__(self,folder,native,open_page,stop,close_page=None):
        self.settings=folder/"tray-disabled"
        self.native=native
        self.open_page=open_page
        self.close_page=close_page
        self.stop=stop
        self.lock=RLock()
        self.exit_pending=Event()
        self.quit_id=0
        self.closed=Event()
        self.path="/"
        self.name=""
        self.space=None
        self.window_key=secrets.token_hex(16)

    def preference(self):
        return not self.settings.exists()

    def state(self):
        state = self.native.enabled
        return {"available":state is not None,"enabled":state is True}

    def change(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("需要明确的托盘开关")
        with self.lock:
            if not enabled and self.name:
                self.native.window(self.name,"show")
            self.native.enable(enabled)
            if enabled:
                self.settings.unlink(missing_ok=True)
            else:
                self.settings.touch()
            return self.state()

    def require(self,key):
        if key!=self.window_key:
            raise PermissionError("仅当前安装打开的桌面窗口可执行此操作")

    def visit(self,key,path):
        self.require(key)
        accepted=session_path(path)
        if accepted is not None:
            self.path=accepted
        return {}

    def show(self):
        with self.lock:
            if not self.native.window(self.name,"show"):
                self.window_key=secrets.token_hex(16)
                self.space,self.name=self.open_page(self.path,self.window_key)
                self.native.window(self.name,"show")
            return self.space

    def hide(self,key,path):
        self.visit(key,path)
        if not self.native.enabled or not self.native.window(self.name,"hide"):
            raise ValueError("未找到此安装的可用托盘和窗口")
        return {"hidden":True}

    def quit(self):
        with self.lock:
            if self.native.window(self.name,"show"):
                self.quit_id += 1
                self.exit_pending.set()
            else:
                self.stop()

    def wait(self,key,ack=None):
        with self.lock:
            self.require(key)
            if type(ack) is int and ack == self.quit_id and not self.closed.is_set():
                self.exit_pending.clear()
        self.exit_pending.wait(4)
        with self.lock:
            self.require(key)
            if self.exit_pending.is_set() and not self.closed.is_set():
                if ack is None:
                    self.exit_pending.clear()
                    return {"action":"quit"}
                return {"action":"quit","id":self.quit_id}
            return {"action":None}

    def close(self):
        self.closed.set()
        self.exit_pending.set()
        self.native.close()
        if self.space and self.close_page:
            self.close_page(self.space,self.name)

def attach(instance,args,server,url,product,folder):
    from local_tray_icon import WindowsIcon
    from local_tray_window import handles
    from local_server import open_ego, close_ego_desktop
    def open_page(path,key):
        base=urlsplit(url)
        title="SCIAuto "+str(base.port)+" · "+secrets.token_hex(12)
        target=urlunsplit(base._replace(path=path,query="desktop="+key))
        before=handles()
        space=open_ego(target,receipt=True,name=title)
        tray.native.workspace.bind(title,before)
        return space,title
    tray=TrayController(folder,None,open_page,server.request_quit,
                        lambda space,name:close_ego_desktop(space,name,urlsplit(url).netloc))
    tray.native=WindowsIcon(product/"release",tray.preference(),lambda action: getattr(tray,action)())
    instance.callback(tray.close)
    server.routes.update({"/local/tray-status":(tray.state,()),"/local/tray-setting":(tray.change,("enabled",)),
                          "/local/tray-hide":(tray.hide,("key","path")),"/local/tray-visit":(tray.visit,("key","path")),
                          "/local/tray-wait":(tray.wait,("key","ack"))})
    return tray
