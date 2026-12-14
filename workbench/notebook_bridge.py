"""Line-oriented control channel inside the offline Python notebook container."""
import json
import re
import select
import signal
import subprocess
import sys

if __package__:
    from .notebook_png import PNG_MIME,PNG_LIMIT,decode_png
    from .notebook_widget_channel import VIEW_MIME, inspect_views, sync_widget

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def send(**value):
    print(json.dumps(value, ensure_ascii=True), flush=True)


class Outputs:
    def __init__(self):
        self.rows = []
        self.views = []
        self.png_remaining=PNG_LIMIT
        self.remaining = 8192
        self.truncated = False

    def keep(self, text):
        kept = text[:self.remaining]
        self.remaining -= len(kept)
        self.truncated |= len(kept) < len(text)
        return kept

    def take(self, message):
        kind = message["msg_type"]
        data = message["content"]
        if kind == "execute_input":
            send(event="executing", count=data["execution_count"])
        elif kind == "stream":
            self.stream(data)
        elif kind in ("display_data", "execute_result"):
            self.display(kind, data)
        elif kind == "error":
            self.error(data)
        elif kind == "clear_output":
            self.rows.clear()
            self.views.clear()
            self.png_remaining=PNG_LIMIT
            self.remaining = 8192

    def stream(self, data):
        text = self.keep(data["text"])
        if not text:
            return
        if self.rows and self.rows[-1].get("name") == data["name"]:
            self.rows[-1]["text"] += text
        else:
            self.append(dict(output_type="stream", name=data["name"], text=text))

    def append(self,row):
        if len(self.rows) < 128:
            self.rows.append(row)
        else:
            self.truncated = True

    def display(self, kind, data):
        text = self.keep(data["data"].get("text/plain", ""))
        row = dict(output_type=kind, data={"text/plain":text}, metadata={})
        if PNG_MIME in data["data"]:
            self.picture(row,data["data"][PNG_MIME])
        view = data["data"].get(VIEW_MIME)
        if isinstance(view,dict) and len(self.views)<16:
            self.views.append(view["model_id"])
            row["data"][VIEW_MIME] = view
        if kind == "execute_result":
            row["execution_count"] = data["execution_count"]
        self.append(row)

    def picture(self,row,encoded):
        raw=decode_png(encoded,self.png_remaining)
        if raw is None:
            self.truncated=True
            row["metadata"]["sciautoImageNotice"]="PNG 无效或超过单元图像限额"
            return
        row["data"][PNG_MIME]=encoded
        self.png_remaining-=len(raw)

    def error(self, data):
        trace = ANSI.sub("", "\n".join(data["traceback"]))
        self.rows.append(dict(output_type="error", ename=data["ename"][:200],
                              evalue=data["evalue"][:1024], traceback=[self.keep(trace)]))


def apply_parameters(client, settings, capture):
    reply=client.execute_interactive(settings,silent=True,store_history=False,allow_stdin=False,
                                     timeout=25,output_hook=capture.take)["content"]
    if reply["status"]=="error":
        capture.error(reply)
    return reply["status"]


def record_views(client, views, result):
    if not views or result["status"]!="ok":
        return
    try:
        result["widgets"]=inspect_views(client,views)
    except (ValueError,KeyError,SyntaxError) as error:
        result["widgetWarning"]=str(error)[:240]


def execute(client, code, settings=None, timeout=95):
    capture=Outputs()
    reply=client.execute_interactive(code,timeout=timeout,store_history=True,allow_stdin=False,
                                     output_hook=capture.take)["content"]
    if reply["status"] not in ("ok","error"):
        raise RuntimeError("Unconfirmed kernel reply")
    result=dict(event="result",status=reply["status"],count=reply["execution_count"])
    if settings and result["status"]=="ok":
        result["status"]=apply_parameters(client,settings,capture)
        result["restoredParameters"]=settings
    record_views(client,capture.views,result)
    send(**result,outputs=capture.rows,truncated=capture.truncated)


def deliver(client,command):
    if isinstance(command,str):
        return execute(client,command)
    if command["op"]=="execute":
        return execute(client,command["source"],timeout=command["timeout"])
    if command["op"]=="restore":
        return execute(client,command["source"],command["settings"])
    change_widget(client,command)


def change_widget(client,command):
    capture=Outputs()
    send(event="executing", count=command["count"])
    try:
        widget=sync_widget(client,command,capture)
    except (ValueError,KeyError,SyntaxError) as error:
        send(event="result",kind="widget",status="stale",message=str(error)[:240],outputs=capture.rows)
        return
    status="error" if any(o["output_type"]=="error" for o in capture.rows) else "ok"
    send(event="result",kind="widget",status=status,count=command["count"],widgets=widget,
         input={k:command[k] for k in ("name","target","trait","value")},outputs=capture.rows,truncated=capture.truncated)


def read_commands(client):
    while True:
        try:
            ready = select.select([sys.stdin], [], [], 900)[0]
        except OSError:
            ready = [sys.stdin]
        if not ready:
            break
        line = sys.stdin.readline()
        if not line:
            break
        deliver(client, json.loads(line))


class _StreamForwarder:
    def __init__(self, name, hook):
        self.name = name
        self.hook = hook

    def write(self, text):
        if text and self.hook:
            self.hook({"msg_type": "stream", "content": {"name": self.name, "text": str(text)}})
        return len(text or "")

    def flush(self):
        pass


class _InProcessClient:
    def __init__(self):
        self.ns = {"__name__": "__main__", "__builtins__": __builtins__}
        self.count = 0

    def execute_interactive(self, code, timeout=95, store_history=True, allow_stdin=False, silent=False, output_hook=None):
        import ast
        import base64
        import contextlib
        import io
        import traceback

        if store_history and not silent:
            self.count += 1
        cur_count = self.count
        if output_hook and not silent:
            output_hook({"msg_type": "execute_input", "content": {"execution_count": cur_count}})

        out_fwd = _StreamForwarder("stdout", None if silent else output_hook)
        err_fwd = _StreamForwarder("stderr", None if silent else output_hook)
        try:
            with contextlib.redirect_stdout(out_fwd), contextlib.redirect_stderr(err_fwd):
                tree = ast.parse(code, filename="<notebook>", mode="exec")
                last_expr = None
                if tree.body and isinstance(tree.body[-1], ast.Expr):
                    last_expr = ast.Expression(tree.body.pop().value)
                    ast.fix_missing_locations(tree)
                    ast.fix_missing_locations(last_expr)
                if tree.body:
                    exec(compile(tree, "<notebook>", "exec"), self.ns)
                val = eval(compile(last_expr, "<notebook>", "eval"), self.ns) if last_expr is not None else None
                if val is not None and output_hook and not silent:
                    output_hook({
                        "msg_type": "execute_result",
                        "content": {"data": {"text/plain": repr(val)}, "metadata": {}, "execution_count": cur_count},
                    })
                plt = sys.modules.get("matplotlib.pyplot")
                if plt is not None and output_hook and not silent:
                    for num in list(plt.get_fignums()):
                        fig = plt.figure(num)
                        buf = io.BytesIO()
                        fig.savefig(buf, format="png", bbox_inches="tight")
                        plt.close(fig)
                        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                        output_hook({"msg_type": "display_data", "content": {"data": {PNG_MIME: b64, "text/plain": "<Figure>"}, "metadata": {}}})
            return {"content": {"status": "ok", "execution_count": cur_count}}
        except BaseException as exc:
            tb = traceback.format_exception(type(exc), exc, exc.__traceback__)
            if output_hook and not silent:
                output_hook({
                    "msg_type": "error",
                    "content": {"ename": type(exc).__name__, "evalue": str(exc), "traceback": tb},
                })
            return {"content": {"status": "error", "execution_count": cur_count, "ename": type(exc).__name__, "evalue": str(exc), "traceback": tb}}


def main():
    import os
    import tempfile

    work_cwd = "/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir()
    try:
        from jupyter_client import KernelManager
    except ImportError:
        os.chdir(work_cwd)
        send(event="ready")
        read_commands(_InProcessClient())
        return
    manager = KernelManager(kernel_name="python3")
    manager.start_kernel(cwd=work_cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    client = manager.client()
    try:
        client.start_channels()
        client.wait_for_ready(timeout=25)
        if hasattr(signal, "SIGUSR1"):
            signal.signal(signal.SIGUSR1, lambda *_: manager.interrupt_kernel())
        send(event="ready")
        read_commands(client)
    finally:
        client.stop_channels()
        manager.shutdown_kernel(now=True)


if __name__ == "__main__":
    main()
