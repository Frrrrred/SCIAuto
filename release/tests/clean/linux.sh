#!/bin/bash
# No source directory on the application's import path. Only a public release and synthetic data.
set -euo pipefail
[[ $RUNNER_ENVIRONMENT == github-hosted && $GITHUB_REPOSITORY == Frrrrred/SCIAuto ]]
umask 077
cd "$RUNNER_TEMP"
proof() { printf '%s\n' "$1" >> "$RUNNER_TEMP/linux.events"; }
unset DOCKER_HOST DOCKER_CONTEXT
test -z "$(docker image ls --format '{{.Repository}}' | grep -E 'sciauto' || true)"
test ! -e "$HOME/.cc-switch"
test ! -e "$HOME/.config/sciauto"
echo "${SCIAUTO_TEST_ZIP_SHA:?missing tested package digest}  clean.zip" | sha256sum -c -
python3 -IB -m zipfile -e clean.zip ./clean
R=$PWD/clean/SCIAuto
python3 -IB - "$R" <<'PY'
from pathlib import Path
import os, sys, json
manifest = json.loads((Path(sys.argv[1]) / 'components.json').read_bytes())
assert manifest['applicationCommit'] == manifest['distributionCommit'] == os.environ['GITHUB_SHA']
PY
S=$PWD/fresh-state
project=sciauto-desktop-$(id -u)
engine=unix:///var/run/docker.sock
mkdir "$S" synthetic
cd "$R"
common=(--runtime "$R" --state "$S" --docker-host "$engine")
tag=local/sciautomemory:1.1.0-r1
for attempt in 1 2; do
  python3 -IB local_setup.py fetch-memory --runtime "$R" --docker-host "$engine"
  docker inspect --type=image "$tag" --format '{{.Id}} {{.Architecture}}'
done
test -z "$(docker ps -aq --filter ancestor=$tag)"
mem=$(docker run --pull=never -d --shm-size=1g -p 127.0.0.1:8888:8888 -p 127.0.0.1:9999:9999 "$tag")
for attempt in {1..48}; do
  if docker exec "$mem" python3 -IB /opt/health.py 2>/dev/null; then break; fi
  sleep 4
done
curl -fsS http://127.0.0.1:8888/health/ready | python3 -c 'import sys,json; assert json.load(sys.stdin)["status"]=="healthy"'
curl -fsSL http://127.0.0.1:9999/ -o "$S/home"
grep -o '<title>SCIAutoMemory Control Plane</title>' "$S/home"
proof memory
python3 -IB local_setup.py configure "${common[@]}" --mode local-docker --build-from-source --projects-dir "$RUNNER_TEMP/synthetic" --port 57981 > "$S/config.out"
docker image ls --format '{{.Repository}} {{.Tag}} {{.Size}}' | grep sciauto
python3 -IB local_setup.py ensure-docker "${common[@]}" --apply-project "$project" --verify-installation
python3 -IB installation_check.py --project "$project" --roles workbench,paper,science,typesetter --port 57981 --docker-host "$engine" --require-pair
web=$(docker ps -q --filter label=com.docker.compose.service=sciauto-web --filter label=com.docker.compose.project="$project")
proof fourRoles
docker exec -i --user sciauto "$web" python3 -IB - <<'PY'
import json, os
from workbench import container_rpc
from workbench.host_pair import HostPair
client = HostPair(os.environ["SCIAUTO_HOST_PAIR"])
assert client.check_bridge() and not client.catalog()
print("clean profile, connected bridge, no preconfigured models")
assert client.hindsight("ready","sciauto-"+"a"*32,{}) == {"ready":True,"port":8888}
print("verified SCIAutoMemory via the installed host bridge")
def call(name,args):
    body = json.dumps(dict(jsonrpc="2.0",id=1,method="tools/call",params=dict(name=name, arguments=args))).encode()
    data=container_rpc._probe_endpoint(os.environ["SCIAUTO_PAPER_MCP_URL"],"/mcp",body,20)
    result=data["result"]
    assert not result["isError"] and result["structuredContent"]["ok"]
    print("executed",name)
    return result["structuredContent"]
assert "proseAudit" in call("prose_deai_audit",{"text":"We fitted the linear regression to six observations.","humanize":False})
assert "reviewConvergence" in call("integrity_failure_audit",{"code_text":"y = 2*x + 3", "manuscript_text":"Six observations were measured."})
PY
proof hostBridge
proof mcp
docker restart "$web" >/dev/null
for attempt in {1..30}; do
  if curl -fsS http://127.0.0.1:57981/local/instance -o /dev/null; then break; fi
  sleep 2
done
python3 -IB installation_check.py --project "$project" --roles workbench,paper,science,typesetter --port 57981 --docker-host "$engine" --require-pair
proof restart
curl -fsSL --retry 3 -o "$RUNNER_TEMP/cc-switch.deb" https://github.com/farion1231/cc-switch/releases/download/v4.0.56/CC-Switch-v4.0.56-Linux-x86_64.deb
echo "0d82f0543d08da2794a6e6538d01a81e3c987601fe6bf82565560a0c44aab4ff  $RUNNER_TEMP/cc-switch.deb" | sha256sum -c -
sudo apt-get update -qq
sudo apt-get install -y --no-install-recommends "$RUNNER_TEMP/cc-switch.deb" xvfb xauth
dbus-run-session -- xvfb-run -a python3 -B "$GITHUB_WORKSPACE/release/tests/clean/cc_linux.py" "$web"
proof ccSwitch
docker stop -t 45 "$mem"
test "$(docker inspect --format '{{.State.Running}}' "$mem")" = false
proof memoryStopped
python3 -IB local_setup.py stop-host-pair --state "$S"
proof hostPairStopCommand
