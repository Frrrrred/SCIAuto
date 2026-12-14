"""Owners' interactive SSH terminals backed by project-specific tmux sessions."""
import re
from threading import RLock
from contextlib import ExitStack, contextmanager
import local_remote_project as copies
import local_ssh
import local_ssh_transport as ssh
import gui_askpass
from local_terminal import Session, Terminals, dimensions
from workbench.project import Busy

SCHEMA="""CREATE TABLE IF NOT EXISTS ssh_terminal_tabs(
    copy TEXT NOT NULL,id TEXT NOT NULL,number INTEGER NOT NULL,position INTEGER NOT NULL,PRIMARY KEY(copy,id))"""


def ident(value):
    if not isinstance(value,str) or not re.fullmatch("[a-f0-9]{32}",value):
        raise ValueError("远端终端标识无效")
    return value


def peer_command(copy,key,op):
    bundle="sciauto-r3-"+ident(copy)
    name="t"+ident(key)
    tmux="tmux -f /dev/null -L "+bundle
    if op in ("new","resume"):
        mark="../.terminal-"+key
        attach="exec "+tmux+" attach-session -t ="+name
        return ("cd ~/"+bundle+"/files || exit 41; umask 077; "
                +"if test -f "+mark+"; then "+attach+"; fi; "
                +tmux+" has-session -t ="+name+" 2>/dev/null || "+tmux+" new-session -d -s "+name+" || exit 42; "
                +": > "+mark+" && "+attach)
    if op=="close":
        return tmux+" kill-session -t ="+name
    raise ValueError("未知远端终端操作")


def interactive_argv(row,copy,key,op):
    argv,_=ssh.arguments(row,"")
    argv[argv.index("-T")]="-tt"
    i=argv.index("BatchMode=yes")
    argv[i:i+1]=["BatchMode=no","-o","NumberOfPasswordPrompts=1","-o","EscapeChar=none"]
    return [*argv,peer_command(copy,key,op)]


def tabs(db,copy):
    db.execute(SCHEMA)
    return [dict(row) for row in db.execute("SELECT id,number FROM ssh_terminal_tabs WHERE copy=? ORDER BY position",(copy,))]


def member(db,copy,key):
    if key not in {r["id"] for r in tabs(db,copy)}:
        raise KeyError("此工程中没有该终端")


def remember(db,copy,key):
    ident(key)
    rows=tabs(db,copy)
    if any(r["id"]==key for r in rows):return
    if len(rows)>=4:raise Busy("每个远端工程最多打开四个终端")
    number=1+max((r["number"] for r in rows),default=0)
    db.execute("INSERT INTO ssh_terminal_tabs VALUES(?,?,?,?)",(copy,key,number,number))


def reorder(db,copy,key,after):
    order=[r["id"] for r in tabs(db,copy)]
    if key==after:raise ValueError("终端不能排在自身之后")
    if key not in order or (after is not None and after not in order):raise KeyError("终端列表已改变")
    order.remove(key)
    order.insert(0 if after is None else order.index(after)+1,key)
    db.executemany("UPDATE ssh_terminal_tabs SET position=? WHERE copy=? AND id=?",[(i,copy,k) for i,k in enumerate(order)])
    return {"sessions":tabs(db,copy)}


class RemotePool:
    def __init__(self):
        self.spaces={}
        self.lock=RLock()
        self.closed=False
        self.closing=set()

    def space(self,copy,version):
        if self.closed:raise Busy("桌面正在退出")
        key=(version,copy)
        if key not in self.spaces:self.spaces[key]=Terminals()
        return self.spaces[key]

    def _drain(self, keys):
        with ExitStack() as closing:
            for key in reversed(keys):
                closing.callback(self.spaces.pop(key).close_all)

    def invalidate(self, version):
        with self.lock:
            self._drain([key for key in self.spaces if key[0] == version])

    def close_all(self):
        with self.lock:
            self.closed = True
            self._drain(list(self.spaces))


def launch(space,row,copy,key,op,cols,rows):
    dimensions(cols,rows)
    with space.lock:
        previous=space.sessions.get(key)
        if previous and previous.proc.poll() is None and previous.reader.is_alive():
            return {"session":key}
    space.close(key)
    process=Session(cols,rows,interactive_argv(row,copy,key,op))
    process.connection=None
    with space.lock:space.sessions[key]=process
    return {"session":key}


def open_tab(space,db,copy,row,op,args):
    key=args["intent"] if op=="create" else args["session"]
    if op=="create":remember(db,copy,key)
    else:member(db,copy,key)
    return launch(space,row,copy,key,"new" if op=="create" else "resume",args["cols"],args["rows"])


def end_remote(copy,row,args):
    key=ident(args["session"])
    # A missing session is success only after checking the exact project-specific server.
    base="tmux -L sciauto-r3-"+ident(copy)
    close=peer_command(copy,key,"close")
    command=("command -v tmux >/dev/null || exit 42; "
             +"if "+base+" has-session -t =t"+ident(key)+" 2>/dev/null; then "+close+"; "
             +"elif "+base+" list-sessions >/dev/null 2>&1; then true; "
             +"else test ! -S \"\u0024{TMUX_TMPDIR:-/tmp}/tmux-$(id -u)/sciauto-r3-"+copy+"\"; fi")
    clean="rm -f -- ~/sciauto-r3-"+copy+"/.terminal-"+key
    ssh.exchange(row,args["password"],command+" && "+clean,b"",18)


def view_action(space,op,args):
    key=args["session"]
    if op=="attach":
        with space.lock:
            if key not in space.sessions:return {"disconnected":True}
        return space.attach(key)
    actions={"read":lambda:space.read(key,args["cursor"]),
             "write":lambda:space.write(key,args["sequence"],args["input"]),
             "resize":lambda:space.resize(key,args["cols"],args["rows"])}
    return actions[op]()


def operate(space,db,copy,row,op,args):
    if op in ("create","resume"):return open_tab(space,db,copy,row,op,args)
    if op=="workspace":return {"sessions":tabs(db,copy)}
    if op=="reorder":return reorder(db,copy,args["session"],args["after"])
    if op=="disconnect":
        member(db,copy,args["session"])
        return space.close(args["session"])
    if op=="detach":return space.detach(args["connection"])
    return view_action(space,op,args)


@contextmanager
def authorized(library,alias,version,project):
    ident(project)
    with library.remote_source(project) as (source,user),library.profile_scope(None) as (profile,owner):
        with library.remote_terminals.lock,source.transaction() as src,profile.transaction(write=True) as db:
            source.authorize(src,user,"manage")
            profile.authorize(db,owner,"manage")
            row=local_ssh.selected(db,alias,version)
            copy=copies.binding(db,source.id,row,"terminal")["intent"]
            yield library.remote_terminals.space(copy,version),db,copy,row


def close_terminal(library,scope,args):
    pool=library.remote_terminals
    key=ident(args["session"])
    with authorized(library,*scope) as (_,db,copy,row):
        member(db,copy,key)
        item=(copy,key)
        if item in pool.closing:raise Busy("正在关闭远端终端")
        pool.closing.add(item)
    try:
        end_remote(copy,row,args)
        with authorized(library,*scope) as (space,db,copy,_):
            space.close(key)
            db.execute("DELETE FROM ssh_terminal_tabs WHERE copy=? AND id=?",(copy,key))
        return {"closed":True}
    finally:
        with pool.lock:pool.closing.discard(item)


def login_shell(row, password, cols, rows):
    argv, environment = ssh.arguments(row, password)
    i = argv.index("-T")
    argv[i:i+1] = ["-tt", "-o", "EscapeChar=none"]
    # The SSH process can outlive this window. Hand over the secret only at the prompt.
    return Session(cols, rows, argv, environment=gui_askpass.once(environment))


def login_action(space, row, op, args):
    if op == "workspace":
        return space.inventory()
    if op == "create":
        return space.create(args["intent"], args["cols"], args["rows"],
                            factory=lambda c, r: login_shell(row, args.get("password", ""), c, r))
    if op == "reorder":
        return space.reorder(args["session"], args["after"])
    if op == "close":
        return space.close(args["session"])
    if op == "detach":
        return space.detach(args["connection"])
    return view_action(space, op, args)


def login_terminal(library, alias, version, project, op, args):
    # A login shell belongs to the saved profile. It never prepares or uploads a project.
    scope = "login:" + (ident(project) if project else "")
    with ExitStack() as stack:
        profile, owner = stack.enter_context(library.profile_scope(None))
        if project and project != profile.id:
            source, user = stack.enter_context(library.remote_source(project))
            source.authorize(stack.enter_context(source.transaction()), user, "manage")
        stack.enter_context(library.remote_terminals.lock)
        with profile.transaction() as db:
            profile.authorize(db, owner, "manage")
            row = local_ssh.selected(db, alias, version)
            space = library.remote_terminals.space(scope, version)
            return login_action(space, row, op, args)


def remote_terminal(library,alias,version,project,op,args):
    if args.get("direct") is True:
        return login_terminal(library, alias, version, project, op, args)
    scope=(alias,version,project)
    if op=="close":return close_terminal(library,scope,args)
    with authorized(library,*scope) as (space,db,copy,row):
        if (copy,args.get("session") or args.get("intent")) in library.remote_terminals.closing:
            raise Busy("正在关闭远端终端")
        return operate(space,db,copy,row,op,args)
