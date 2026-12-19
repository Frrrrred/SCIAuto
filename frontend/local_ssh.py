"""User-owned connection profiles consumed by the active OpenSSH client."""
import json
import re
import ssh_endpoint
import local_ssh_transport
import local_ssh_trust as trust
from uuid import uuid4
import local_subagents as profiles
from workbench import turns
from workbench.project import Busy

ALIAS = r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
SCHEMA="""CREATE TABLE IF NOT EXISTS ssh_hosts(alias TEXT PRIMARY KEY COLLATE NOCASE, user TEXT NOT NULL,
    hostName TEXT NOT NULL, port INTEGER NOT NULL, note TEXT NOT NULL, version TEXT NOT NULL)"""
# Older personal databases also carry hostKey. Leave extra columns private and intact.
PROFILE_COLUMNS = "alias,user,hostName,port,note,version"
# Only description edits need an entry. Pre-existing profiles use their CAS
# version as the first execution generation, including for interrupted copies.
EXECUTIONS = """CREATE TABLE IF NOT EXISTS ssh_execution_versions(
    version TEXT PRIMARY KEY, generation TEXT NOT NULL)"""


def connection(row):
    return (row["user"], row["hostName"].lower(), row["port"],
            row.get("proxyJump"), row.get("identityName"))


def execution_version(row):
    return row.get("_executionVersion", row["version"])


def _generation(db, version):
    if turns.exists(db, "ssh_execution_versions"):
        row = db.execute("SELECT generation FROM ssh_execution_versions WHERE version=?", (version,)).fetchone()
        if row:
            return row[0]
    return version


def execution_generations(db):
    """Only return generations still owned by a live profile."""
    query = "SELECT version FROM ssh_hosts"
    if turns.exists(db, "ssh_execution_versions"):
        query = """SELECT coalesce(e.generation,h.version) FROM ssh_hosts h
                   LEFT JOIN ssh_execution_versions e ON h.version=e.version"""
    for (generation,) in db.execute(query):
        yield generation


def execution_profile(db, alias, version):
    return selected(db, alias, version) | {"_executionVersion": _generation(db, version)}


def check_execution(db, row):
    current = db.execute("SELECT version FROM ssh_hosts WHERE alias=?", (row["alias"],)).fetchone()
    if not current:
        raise Busy("服务器已移除，请刷新")
    active = execution_profile(db, row["alias"], current[0])
    if execution_version(active) != execution_version(row) or connection(active) != connection(row):
        raise Busy("主机配置已变化，请重新确认")
    if active.get("_trustedKey") != row.get("_trustedKey"):
        raise Busy("主机公钥已变化，请重新验证主机身份")
    return active


def _change_execution(db, previous, replacement=None):
    generation = _generation(db, previous["version"])
    if turns.exists(db, "ssh_execution_versions"):
        db.execute("DELETE FROM ssh_execution_versions WHERE version=?", (previous["version"],))
    if replacement and connection(previous) == connection(replacement):
        db.execute(EXECUTIONS)
        db.execute("INSERT INTO ssh_execution_versions(version,generation) VALUES(?,?)",
                   (replacement["version"], generation))
    elif turns.exists(db, "remote_transfer"):
        from local_remote_blocks import invalidate_uploads
        invalidate_uploads(db, generation)


def valid(fields):
    required={"alias","user","hostName","port","note"}
    profiles.ensure(isinstance(fields,dict) and required <= fields.keys() <= required.union(ssh_endpoint.OPTIONAL),"服务器字段无效")
    profiles.ensure(isinstance(fields["alias"],str) and re.fullmatch(ALIAS,fields["alias"]),"服务器别名无效")
    ssh_endpoint.validate(fields)
    profiles.ensure(isinstance(fields["note"],str) and len(fields["note"])<=200,"备注限 200 字")
    return fields | {"note":" ".join(fields["note"].split())}


def _columns(db):
    extra = any(row[1]=="connectionOptions" for row in db.execute("PRAGMA table_info(ssh_hosts)"))
    return PROFILE_COLUMNS + (",connectionOptions" if extra else "")


def _profile(row):
    fields = dict(row)
    options = json.loads(fields.pop("connectionOptions", "{}"))
    profiles.ensure(isinstance(options,dict) and options.keys() <= set(ssh_endpoint.OPTIONAL), "SSH 连接选项无效")
    return fields | options


def listing(project,lease):
    with project.transaction() as db:
        project.authorize(db,lease,"manage")
        rows=db.execute(f"SELECT {_columns(db)} FROM ssh_hosts ORDER BY alias") if turns.exists(db,"ssh_hosts") else ()
        return {"items":[_profile(row) for row in rows]}


def save(project,lease,version,fields):
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"manage")
        db.execute(SCHEMA)
        fields=fields|{"version":uuid4().hex}
        options = {k: fields[k] for k in ssh_endpoint.OPTIONAL if k in fields}
        if options and _columns(db)==PROFILE_COLUMNS:
            db.execute("""ALTER TABLE ssh_hosts ADD COLUMN connectionOptions TEXT NOT NULL DEFAULT '{}'""")
        if version is None:
            changed=db.execute(f"""INSERT INTO ssh_hosts({PROFILE_COLUMNS})
                                   VALUES(:alias,:user,:hostName,:port,:note,:version)
                                   ON CONFLICT(alias) DO NOTHING""", fields)
        else:
            profiles.token(version)
            previous = selected(db, fields["alias"], version)
            changed=db.execute("""UPDATE ssh_hosts SET user=:user,hostName=:hostName,port=:port,note=:note,version=:version
                                  WHERE alias=:alias AND version=:previous""",fields|{"previous":version})
        profiles.changed(changed)
        if options or (version is not None and _columns(db)!=PROFILE_COLUMNS):
            db.execute("UPDATE ssh_hosts SET connectionOptions=? WHERE alias=? AND version=?",
                       (json.dumps(options),fields["alias"],fields["version"]))
        if version is not None:
            _change_execution(db, previous, fields)
            trust.forget_unused(db, previous, routes=_columns(db)!=PROFILE_COLUMNS)
        return fields


def selected(db,alias,version):
    profiles.token(version)
    if turns.exists(db,"ssh_hosts"):
        row=db.execute(f"SELECT {_columns(db)} FROM ssh_hosts WHERE alias=? AND version=?",(alias,version)).fetchone()
        if row:
            profile = _profile(row)
            ssh_endpoint.validate(profile)
            pin = None if profile.get("proxyJump") else trust.stored(db, profile)
            if pin:
                profile["_trustedKey"] = pin
            return profile
    raise Busy("服务器已修改或移除，请刷新")


def identity_reply(raw):
    name=raw.rstrip(b"\r\n").decode("ascii")
    ssh_endpoint.check_address(name)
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
        if row.get("proxyJump"):
            raise profiles.InvalidProfile("跳板连接需让工作台运行环境的 OpenSSH 预先信任跳板机和目标主机的公钥。未直连扫描内网地址。") from error
        if "_trustedKey" in row or lib is None:
            raise profiles.InvalidProfile("主机公钥与已确认的记录不匹配，连接已停止。请联系管理员核对。") from error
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
        text = "Host {alias}\n    HostName {hostName}\n    User {user}\n    Port {port}\n".format_map(row)
        if row.get("proxyJump"):
            text += "    ProxyJump " + row["proxyJump"] + "\n"
        if row.get("identityName"):
            text += "    IdentityFile ~/.ssh/" + row["identityName"] + "\n    IdentitiesOnly yes\n"
        return {"text":text}


def remove(project,lease,alias,version):
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"manage")
        row = selected(db,alias,version)
        db.execute("DELETE FROM ssh_hosts WHERE alias=? AND version=?",(alias,version))
        _change_execution(db, row)
        trust.forget_unused(db, row, routes=_columns(db)!=PROFILE_COLUMNS)
    return {"removed":True}
