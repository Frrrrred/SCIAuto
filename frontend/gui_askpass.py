"""Single-use localhost handoff to OpenSSH's password prompt."""
import hmac
import os
import secrets
import socket
import sys
import threading
from pathlib import Path


def serve(listener,nonce,secret):
    try:
        with listener:
            conn,_=listener.accept()
            with conn:
                conn.settimeout(3)
                with conn.makefile("rb") as stream:
                    supplied=stream.readline(80).rstrip(b"\n")
                if hmac.compare_digest(nonce,supplied):conn.sendall(secret.encode())
    except OSError:pass


def once(env):
    password=env.pop("SCIAUTO_SSH_ONCE","")
    if not password:return env
    listener=socket.socket()
    listener.bind(("127.0.0.1",0))
    listener.listen(1)
    listener.settimeout(15)
    nonce=secrets.token_hex(32)
    env.update(SCIAUTO_PROMPT_PORT=str(listener.getsockname()[1]),SCIAUTO_PROMPT_NONCE=nonce,
               SCIAUTO_PROMPT_PY=Path(sys.executable).as_posix(),SCIAUTO_PROMPT_HELPER=Path(__file__).as_posix())
    threading.Thread(target=serve,args=(listener,nonce.encode(),password),daemon=True).start()
    return env


def emit():
    with socket.create_connection(("127.0.0.1",int(os.environ["SCIAUTO_PROMPT_PORT"])),timeout=4) as sock:
        sock.sendall(os.environ["SCIAUTO_PROMPT_NONCE"].encode()+b"\n")
        with sock.makefile("rb") as stream:data=stream.read(8192)
    if not data:return 1
    sys.stdout.buffer.write(data+b"\n")
    return 0


if __name__=="__main__":sys.exit(emit())
