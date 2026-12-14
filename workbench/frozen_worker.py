"""Read the mounted release under the same project lease at launch, resume and publication."""
from contextlib import contextmanager, ExitStack


@contextmanager
def authorized(project, lease):
    with project.transaction(write=True) as db, project._mutex:
        project.authorize(db, lease)
        yield


def read_version(project,lease,worker):
    return read(project,lease,worker)


def read(project, lease, worker, fd=None):
    if worker is None:
        raise RuntimeError("请从已验证的冻结源码启动 SCIAuto")
    ticket = object()
    with ExitStack() as stack:
        with authorized(project, lease):
            project.retain(ticket)
            stack.callback(project.release, ticket)
            process = stack.enter_context(worker.start() if fd is None else worker.start(fd))
        process.ready()
        with authorized(project, lease):
            process.grant()
        version = process.result()
        with authorized(project, lease):
            return version
