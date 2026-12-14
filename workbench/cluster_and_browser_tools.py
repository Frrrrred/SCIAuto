"""Read scoped Slurm observations, write local job drafts and retrieve public academic pages."""
import html
import ipaddress
import os
from . import slurm_policy, slurm_observations
import re
from urllib.parse import urlparse

from . import agent_tools

TOOLPACK = "cluster_browser"

LABELS = {
    "sciauto_slurm_job": "生成并预检受控 Slurm GPU 作业（禁 headnode / 空闲节点预检 / 断点续训）",
    "sciauto_browser_research": "读取公开学术网页并在遇验证码或登录墙时交还人工接管",
}

_ANTIBOT_AND_LOGIN_PATTERNS = (
    ("captcha_or_antibot_gate", re.compile(r"cf-turnstile", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"g-recaptcha", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"hcaptcha", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"altcha-widget", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"verify\s+you\s+are\s+human", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"just\s+a\s+moment.*?cloudflare", re.I | re.S)),
    ("captcha_or_antibot_gate", re.compile(r"captcha-delivery", re.I)),
    ("login_wall_gate", re.compile(r"<input\b[^>]*type=[\"']password[\"']", re.I)),
    ("login_wall_gate", re.compile(r"<title[^>]*>\s*(?:sign\s+in|log\s+in|institutional\s+login|sso\s+login)\b", re.I)),
)


def _node_groups(text):
    start, bracket = 0, False
    for i, char in enumerate(text):
        if char == "[":
            bracket = True
        elif char == "]":
            bracket = False
        elif char == "," and not bracket:
            yield text[start:i].strip()
            start = i + 1
    yield text[start:].strip()


def _node_range(prefix, span):
    match = re.fullmatch(r"([0-9]{1,6})(?:-([0-9]{1,6}))?", span)
    if not match:
        raise ValueError("节点范围无效或过大")
    low, high = match.groups()
    first, last = int(low), int(high or low)
    if not 0 <= last - first <= 255:
        raise ValueError("节点范围无效或过大")
    for i in range(first, last + 1):
        yield slurm_policy.token(f"{prefix}{i:0{len(low)}d}")


def _expand_slurm_nodelist(expr: str):
    text = str(expr or "").strip()
    nodes = []
    if text:
        for group in _node_groups(text):
            match = re.fullmatch(r"([A-Za-z0-9._-]+)\[([0-9,\-]+)\]", group)
            if not match:
                nodes.append(slurm_policy.token(group))
                continue
            for span in match[2].split(","):
                nodes.extend(_node_range(match[1], span))
    return nodes


def _sinfo_row(line, node_long):
    """Normalize host probe, per-node and standard sinfo output for offline hints."""
    if "|" in line:
        fields = line.split("|")
        return fields if len(fields) == 4 else None
    cols = line.split()
    if len(cols) < 4:
        return None
    if node_long or cols[1].isdigit():
        return cols[0], cols[2], cols[3], "up"
    if len(cols) >= 6 and cols[3].isdigit():
        return cols[5], cols[0], cols[4], cols[1]
    return None


def _sinfo_rows(text):
    node_long = False
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        heading = line.split(maxsplit=1)[0].upper()
        if heading == "JOBID" or "---SQUEUE---" in line.upper():
            break
        if heading in ("NODELIST", "PARTITION"):
            node_long = heading == "NODELIST"
            continue
        if heading in ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"):
            continue
        row = _sinfo_row(line, node_long)
        if row:
            yield row


def parse_sinfo_idle_nodes(sinfo_text: str, partition=None):
    idle, busy = {}, {}
    for hosts, part, state, availability in _sinfo_rows(sinfo_text):
        if partition and part.rstrip("*") != partition:
            continue
        dest = idle if availability.lower() == "up" and state.lower() == "idle" else busy
        for node in _expand_slurm_nodelist(hosts):
            if not slurm_policy.management(node):
                dest[node] = None
    return [node for node in idle if node not in busy], list(busy)


def _cancel_job(ctx, args):
    route = slurm_observations.cancel_route(ctx.project_path, ctx.chat_id, ctx.lease, "sciauto_slurm_job", args)
    if not route or not ctx.slurm_cancel or not getattr(ctx, "_last_has_approved_ticket", False):
        return {"ok": False, "error": "需要本会话唯一的作业登记和本次取消审批"}
    ctx.guard()
    result = ctx.slurm_cancel(route)
    return dict(result, ok=result.get("state") == "cancel-requested")


def _job_paths(args, observation, draft):
    host = os.environ.get("SCIAUTO_SLURM_WORKSPACE")
    directory = observation.get("directory")
    authority = directory or host
    work = args.get("remote_workdir")
    checkpoint, requested = args.get("checkpoint_path"), args.get("allowed_prefix")
    if not any((draft, work, checkpoint, requested)):
        return {"remoteWorkdir": authority, "pathAuthorized": bool(authority)}
    work = slurm_policy.remote_path(work or authority or "")
    bounds = [slurm_policy.remote_path(x) for x in (directory, host, requested) if x]
    if not authority:
        bounds.append(work)
    return _check_paths(work, checkpoint, bounds, bool(authority))


def _check_paths(work, checkpoint, bounds, authorized):
    if any(not slurm_policy.within(work, root) for root in bounds):
        return {"ok": False, "blockedByGate": "unauthorized_remote_path", "error": "目标工作目录超出路径范围"}
    path = slurm_policy.remote_path(checkpoint or work + "/checkpoints/latest.pt")
    if any(not slurm_policy.within(path, root) for root in bounds):
        return {"ok": False, "blockedByGate": "unauthorized_checkpoint_path", "error": "检查点超出路径范围"}
    return {"remoteWorkdir": work, "pathAuthorized": authorized, "checkpointPath": path}


def _node_proof(observation):
    proof = observation.get("idleCheck")
    if not observation.get("fresh") or not isinstance(proof, dict) or not proof.get("checkedAt"):
        return {}
    if not isinstance(proof.get("available", {}), dict):
        return {}
    try:
        slurm_policy.compute_node(proof.get("node"))
        slurm_policy.token(proof.get("partition"))
    except ValueError:
        return {}
    if proof.get("state") == "MIXED" or (proof.get("state") == "IDLE" and proof.get("queueEmpty") is True):
        return proof
    return {}


def _job_resources(args, draft):
    resources = {"gpus": args.get("gpus", 1), "cpus_per_task": args.get("cpus_per_task", 8)}
    for key, low, high in (("gpus", 0, 8), ("cpus_per_task", 1, 64)):
        if type(resources[key]) is not int or not low <= resources[key] <= high:
            raise ValueError("Slurm GPU/CPU 数量超出支持范围")
    # Preflight checks explicitly requested resources. Drafts also require default resources.
    return resources, resources if draft else {k: v for k, v in resources.items() if k in args}


def _resource_fit(proof, needs):
    """Return (verified, insufficient). Missing capacity differs from insufficient capacity."""
    if not proof:
        return False, False
    available = proof.get("available", {})
    verified = True
    for key, amount in needs.items():
        count, total = ("gpus", "gpuCapacity") if key == "gpus" else ("cpus", "cpuCapacity")
        capacity = available.get(count, proof.get(total) if proof["state"] == "IDLE" else None)
        if type(capacity) is not int or capacity < 0:
            verified = False
        elif amount > capacity:
            return False, True
    return verified, False


def _selection(args, targets, partition, proof):
    if proof:
        # A mixed node can fit the requested resources but must never appear as idle.
        node = proof["node"]
        return node, [node] if proof["state"] == "IDLE" else [], [], False
    snapshot = args.get("mock_sinfo")
    idle, busy = parse_sinfo_idle_nodes(snapshot, partition)
    selected = ",".join(targets) or next(iter(idle), "")
    unavailable = bool(snapshot and (not selected or any(n not in idle for n in targets)))
    return selected, idle, busy, unavailable


def _matches(args, observation, targets):
    proof = _node_proof(observation)
    partition = args.get("partition") or proof.get("partition")
    if partition:
        slurm_policy.token(partition)
    if proof.get("partition") != partition or (targets and targets != [proof.get("node")]):
        proof = {}
    return partition, proof


def _job_preview(ctx, args, targets, draft):
    observation = slurm_observations.current(ctx)
    partition, proof = _matches(args, observation, targets)
    paths = _job_paths(args, observation, draft)
    if paths.get("blockedByGate"):
        return paths
    resources, needs = _job_resources(args, draft)
    verified, insufficient = _resource_fit(proof, needs)
    node, idle, busy, unavailable = _selection(args, targets, partition, proof)
    detail = dict(ok=True, mode="offline-preview" if draft else "node-observation",
                  nodeIdleObserved=proof.get("state") == "IDLE", schedulerVerified=verified,
                  selectedNode=node, idleNodes=idle, skippedBusyNodes=busy, submitted=False,
                  remoteWorkdir=paths["remoteWorkdir"], pathAuthorized=paths["pathAuthorized"],
                  checkedAt=proof.get("checkedAt"), sourceHost=observation.get("host"),
                  verification="observed" if verified else "unverified",
                  message="最近一次调度器预检已核验，提交时重新查询" if verified else "本次请求的调度条件未核验")
    if insufficient:
        return dict(detail, ok=False, error="请求的资源超过节点已核验容量")
    if unavailable:
        return dict(detail, ok=False, error="样例清单未显示所选节点空闲")
    if not draft:
        return detail
    return _job_draft(ctx, args, detail, partition, paths, resources)


def _job_draft(ctx, args, detail, partition, paths, resources):
    if not detail["selectedNode"]:
        return dict(detail, ok=False, error="请选择草案的目标计算节点")
    job_name = re.sub(r"[^A-Za-z0-9_-]+", "_", str(args.get("job_name") or "sciauto_job").strip())[:48] or "sciauto_job"
    user_cmd = args.get("command", "python train.py")
    if not isinstance(user_cmd, str) or not user_cmd.strip() or re.search(r"[\r\n]|#SBATCH", user_cmd, re.I):
        return {
            "ok": False,
            "blockedByGate": "unsafe_shell_command",
            "error": "机械门禁拦截：command 须为单行训练命令且禁止注入 #SBATCH 指令。",
        }
    if re.search(r"[;|&`<>]|\$\(|\x00", user_cmd):
        return {
            "ok": False,
            "blockedByGate": "unsafe_shell_command",
            "error": "机械门禁拦截：command 含有未授权的 Shell 拼接、管道、重定向或命令替换元字符 (; | & ` $( < >)。",
        }

    work = detail["remoteWorkdir"]
    node = detail["selectedNode"]
    checkpoint = paths["checkpointPath"]
    script = _draft_bytes(job_name, node, partition, work, checkpoint, user_cmd.strip(), **resources)
    path = _publish_draft(ctx, f"slurm/{job_name}.sbatch", script)
    return dict(detail, sbatchScriptPath=path, checkpointPath=checkpoint)


def _draft_bytes(job_name, selected_node, partition, remote_workdir, ckpt_path, user_cmd, gpus, cpus_per_task):
    sbatch_lines = [
        "#!/usr/bin/env bash",
        f"#SBATCH --job-name={job_name}",
        *([f"#SBATCH --partition={partition}"] if partition else []),
        f"#SBATCH --nodelist={selected_node}",
        *([f"#SBATCH --gres=gpu:{gpus}"] if gpus else []),
        f"#SBATCH --cpus-per-task={cpus_per_task}",
        f"#SBATCH --chdir={remote_workdir}",
        f"#SBATCH --output={remote_workdir}/logs/%x_%j.out",
        "#SBATCH --requeue",
        "",
        "set -euo pipefail",
        "source /etc/profile >/dev/null 2>&1 || true",
        "source ~/.bashrc >/dev/null 2>&1 || true",
        f"mkdir -p '{remote_workdir}/logs' \"$(dirname '{ckpt_path}')\"",
        "",
        "RESUME_ARGS=\"\"",
        f"if [ -f '{ckpt_path}' ]; then",
        f"  echo '[SCIAuto-Slurm] Resuming from checkpoint: {ckpt_path}'",
        f"  RESUME_ARGS='--resume {ckpt_path}'",
        "fi",
        "",
        f"{user_cmd} $RESUME_ARGS",
        "",
    ]
    return "\n".join(sbatch_lines).encode("utf8")


def _publish_draft(ctx, relative, script):
    from sciauto import fs_atomic

    # The project exists before the first draft. Its lock key stays stable while creating slurm/.
    if ctx.project_path is None:
        raise ValueError("当前会话未关联本地工程工作目录")
    with fs_atomic.get_path_rlock(ctx.project_path):
        ctx.guard()
        path, relative = agent_tools.resolve_workspace_path(ctx.project_path, relative)
        existed = path.is_file()
        before = path.read_bytes() if existed else b""
        if before != script:
            fs_atomic.atomic_write_bytes(path, script)
            agent_tools._record_file_change(ctx, relative, path, before, script, existed_before=existed)
    return relative


def _tool_slurm_job(ctx, args):
    action = str(args.get("action") or "submit-sbatch").strip()
    raw_target = str(args.get("target_node") or "").strip()
    target_nodes = _expand_slurm_nodelist(raw_target)
    if any(map(slurm_policy.management, (raw_target, *target_nodes))):
        return {
            "ok": False,
            "blockedByGate": "headnode_compute_forbidden",
            "error": f"机械门禁拦截：严禁在管理/登录节点 ({raw_target or 'headnode'}) 运行计算任务，请投递至空闲计算节点。",
        }
    if action == "direct-ssh":
        return {
            "ok": False,
            "blockedByGate": "direct_ssh_compute_forbidden",
            "error": f"机械门禁拦截：严禁通过 direct-ssh 在节点 ({raw_target or 'headnode'}) 直接启动不受 Slurm 调度的计算任务，请改用 submit-sbatch。",
        }

    if action == "cancel":
        return _cancel_job(ctx, args)
    if action not in ("preflight", "submit-sbatch"):
        raise ValueError("未知 Slurm 操作")
    return _job_preview(ctx, args, target_nodes, action == "submit-sbatch")


def _assert_public_academic_url(url: str):
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise PermissionError("仅允许访问公开的 http/https 学术网页地址")
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in ("localhost", "ip6-localhost") or host.endswith((".local", ".internal", ".localhost")):
        raise PermissionError(f"安全门禁拦截：禁止通过公开网页读取工具探测本机或内网地址 ({host})")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise PermissionError(f"安全门禁拦截：禁止访问回环、链路本地或私有网段 IP ({host})")
    except ValueError:
        pass


def _tool_browser_research(ctx, args):
    url = str(args["url"]).strip()
    _assert_public_academic_url(url)
    raw_html = agent_tools._http_get_text(url)[: 512 * 1024]

    for gate_kind, pat in _ANTIBOT_AND_LOGIN_PATTERNS:
        if pat.search(raw_html):
            return {
                "ok": False,
                "url": url,
                "needsHumanTakeover": True,
                "blockedReason": gate_kind,
                "message": "检测到目标页面存在人机验证 (CAPTCHA/Turnstile/Altcha) 或受保护登录墙门禁。已严格遵守安全合规准则停止自动抓取，请由用户在可见浏览器窗口人工完成后继续。",
            }

    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, flags=re.I | re.S)
    title = html.unescape(re.sub(r"\s+", " ", title_m.group(1)).strip()) if title_m else url
    cleaned = re.sub(r"<(script|style|noscript)\b[^>]*>.*?</\1>", " ", raw_html, flags=re.I | re.S)
    cleaned = html.unescape(re.sub(r"<[^>]+>", " ", cleaned))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return {
        "ok": True,
        "url": url,
        "needsHumanTakeover": False,
        "title": title[:240],
        "excerpt": cleaned[:4000],
    }


_s, _i = agent_tools._s, agent_tools._i

SCHEMAS = [
    agent_tools._obj_schema(
        "sciauto_slurm_job",
        "Read this chat’s latest host node observation, or generate a local draft. A draft never submits. Supplied sinfo text is only a preview hint. Cancel one registered job by exact ID after human approval.",
        {"action": _s(enum=["preflight", "submit-sbatch", "direct-ssh", "cancel"]),
         "target_node": _s(), "job_id": _s("Exact ID for a chat-owned job on a single registered host"),
         "remote_workdir": _s(), "allowed_prefix": _s(), "job_name": _s(), "partition": _s(),
         "gpus": _i(), "cpus_per_task": _i(), "checkpoint_path": _s(), "command": _s(),
         "mock_sinfo": _s("Optional offline listing for script preview only")},
        omit_empty_req=True,
    ),
    agent_tools._obj_schema(
        "sciauto_browser_research",
        "Fetch and extract structured text from a public academic web page, halting cleanly with needsHumanTakeover=true whenever a CAPTCHA, Turnstile, Altcha, or login gate is encountered.",
        {"url": _s("Public HTTPS URL to read.")},
        required=("url",),
    ),
]

HANDLERS = {
    "sciauto_slurm_job": _tool_slurm_job,
    "sciauto_browser_research": _tool_browser_research,
}
