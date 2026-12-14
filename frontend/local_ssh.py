"""User-owned connection profiles consumed by Windows OpenSSH."""
import re
import local_ssh_transport
import local_ssh_trust as trust
from uuid import uuid4
import local_subagents as profiles
from workbench import turns
from workbench.project import Busy

PATTERNS={"alias":r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", "user":r"[A-Za-z0-9_][A-Za-z0-9._-]{0,31}",
          "hostName":r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}"}
SCHEMA="""CREATE TABLE IF NOT EXISTS ssh_hosts(alias TEXT PRIMARY KEY COLLATE NOCASE, user TEXT NOT NULL,
    hostName TEXT NOT NULL, port INTEGER NOT NULL, note TEXT NOT NULL, version TEXT NOT NULL)"""
# Older personal databases also carry hostKey. Leave extra columns private and intact.
PROFILE_COLUMNS = "alias,user,hostName,port,note,version"


def valid(fields):
    profiles.ensure(isinstance(fields,dict) and fields.keys()==PATTERNS.keys()|{"port","note"},"服务器字段无效")
    for name,pattern in PATTERNS.items():
        profiles.ensure(isinstance(fields[name],str) and re.fullmatch(pattern,fields[name]),"服务器名称、用户或地址无效")
    profiles.ensure(type(fields["port"]) is int and 1<=fields["port"]<=65535,"端口应为 1 至 65535")
    profiles.ensure(isinstance(fields["note"],str) and len(fields["note"])<=200,"备注限 200 字")
    return fields | {"note":" ".join(fields["note"].split())}


def listing(project,lease):
    with project.transaction() as db:
        project.authorize(db,lease,"manage")
        rows=db.execute(f"SELECT {PROFILE_COLUMNS} FROM ssh_hosts ORDER BY alias") if turns.exists(db,"ssh_hosts") else ()
        return {"items":[dict(row) for row in rows]}


def save(project,lease,version,fields):
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"manage")
        db.execute(SCHEMA)
        fields=fields|{"version":uuid4().hex}
        if version is None:
            changed=db.execute(f"""INSERT INTO ssh_hosts({PROFILE_COLUMNS})
                                   VALUES(:alias,:user,:hostName,:port,:note,:version)
                                   ON CONFLICT(alias) DO NOTHING""", fields)
        else:
            profiles.token(version)
            previous = selected(db, fields["alias"], version)
            changed=db.execute("""UPDATE ssh_hosts SET user=:user,hostName=:hostName,port=:port,note=:note,version=:version
                                  WHERE alias=:alias AND version=:previous""",fields|{"previous":version})
            trust.forget_unused(db, previous)
        profiles.changed(changed)
        return fields


def selected(db,alias,version):
    profiles.token(version)
    if turns.exists(db,"ssh_hosts"):
        row=db.execute(f"SELECT {PROFILE_COLUMNS} FROM ssh_hosts WHERE alias=? AND version=?",(alias,version)).fetchone()
        if row:
            profile = dict(row)
            pin = trust.stored(db, profile)
            if pin:
                profile["_trustedKey"] = pin
            return profile
    raise Busy("服务器已修改或移除，请刷新")


def identity_reply(raw):
    name=raw.rstrip(b"\r\n").decode("ascii")
    if not re.fullmatch(PATTERNS["hostName"],name):
        raise ValueError("远端未返回有效的主机名称")
    return name


def identify(row,password=""):
    return identity_reply(local_ssh_transport.hostname(row,password))


def identity(project,lease,alias,version,password="",lib=None):
    def current():
        with project.transaction() as db:
            project.authorize(db,lease,"manage")
            return selected(db,alias,version)
    row=current()
    try:
        host=identify(row,password)
    except trust.UnknownHost as error:
        if "_trustedKey" in row or lib is None:
            raise profiles.InvalidProfile("主机与已确认的指纹不匹配，连接已停止。请联系管理员核对。") from error
        program = local_ssh_transport.client(password)[0]
        key = trust.read_public_key(program, row, error.kind)
        with lib.remote_terminals.lock:
            if current() != row:
                raise Busy("主机信息已变更，请重新测试连通。")
            return trust.remember(lib.ssh_challenges, row, key)
    current()
    return {"alias":row["alias"],"version":row["version"],"host":host}


def export(project,lease,alias,version):
    with project.transaction() as db:
        project.authorize(db,lease,"manage")
        row=selected(db,alias,version)
        return {"text":"Host {alias}\n    HostName {hostName}\n    User {user}\n    Port {port}\n".format_map(row)}


def remove(project,lease,alias,version):
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"manage")
        row = selected(db,alias,version)
        db.execute("DELETE FROM ssh_hosts WHERE alias=? AND version=?",(alias,version))
        trust.forget_unused(db, row)
    return {"removed":True}
