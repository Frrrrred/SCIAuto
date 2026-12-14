"""Local-only timing probe. Run python -B -m frontend.tests.benchmark_navigation at the repository root."""
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter

from local_backend import Library
from local_server import server_for
from workbench.project import Project


def seed(path, count, turns):
    with Project.open(path) as project, project.transaction(write=True) as db:
        db.executemany("INSERT INTO chats(id,actor,model,label) VALUES(?,?,'model','label')",
                       [(str(i), project.owner) for i in range(count)])
        jobs = [(f"{i}/{j}", str(i), project.owner) for i in range(count) for j in range(turns)]
        db.executemany("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES(?,?,?,1,'model','label','done')",
                       jobs)
        messages = []
        for job, chat, _ in jobs:
            for role in ("user", "assistant"):
                hit = int(chat) % 10 == 0 and job.endswith(f"/{turns-1}") and role == "assistant"
                messages.append((job, role, job + (" match" if hit else " data") + " sample" * 10))
        db.executemany("INSERT INTO messages(job,role,text) VALUES(?,?,?)", messages)


def measure(root, count, turns, repetitions):
    site = root / "site"
    site.mkdir()
    (site / "index.html").write_bytes(b"fixture")
    library = Library(root / "projects", [])
    project = library.create("benchmark")
    seed(project["workdir"], count, turns)
    server, launch = server_for(site, library)
    origin, token = launch.split("/#")
    headers = {"Origin": origin, "Authorization": "Bearer " + token, "Content-Type": "application/json"}
    tests = [("navigation", {"query": ""}, count), ("navigation", {"query": "match"}, (count+9)//10),
             ("open", {"project": project["id"]}, count)]
    with server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
        thread.start()
        try:
            for action, params, expected in tests:
                times = []
                for i in range(repetitions + 1):
                    start = perf_counter()
                    connection = HTTPConnection(*server.server_address, timeout=15)
                    try:
                        connection.request("POST", "/local/" + action, json.dumps(params), headers)
                        response = connection.getresponse()
                        raw = response.read()
                        assert response.status == 200, response.status
                        rows = json.loads(raw)["tasks" if action == "navigation" else "chats"]
                    finally:
                        connection.close()
                    elapsed = 1000 * (perf_counter() - start)
                    assert len(rows) == expected
                    if i:
                        assert rows == first
                        times.append(elapsed)
                    else:
                        first = rows
                stable = [(r["id"], r["title"], r["pinned"], r["unread"], r["active"]) for r in first]
                print(count, action, params.get("query", ""), len(first), repetitions, round(median(times), 2),
                      sha256(json.dumps(stable).encode()).hexdigest()[:12], flush=True)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    print("chats operation query matches samples median_ms result_sha256_prefix")
    for size in ((8, 3, 41), (150, 12, 11)):
        with TemporaryDirectory() as tmp:
            measure(Path(tmp), *size)
