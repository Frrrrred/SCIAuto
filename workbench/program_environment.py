"""Bind a reviewed script to its route and deadline without probing a service."""
import hashlib
import os
import re


def subprocess_limit():
    return max(90, int(os.environ.get("SCIAUTO_MAX_SUBPROC_TIMEOUT_SEC") or 1800))


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def selected_image(language):
    from . import agent_tools, research_engine, runtime_paths
    if language == "python":
        return research_engine.role_image("science_notebook")
    if agent_tools.DOCKER_R_IMAGE != runtime_paths.ROLE_DEFAULT_IMAGES["r_kernel"]:
        return agent_tools.DOCKER_R_IMAGE
    return runtime_paths.resolve_container_runtime("r_kernel")["image"]


def _deadline(language, args, transport):
    requested = args.get("timeout_sec", 30 if language == "python" else 60)
    if type(requested) is not int or not 1 <= requested < 2**53:
        raise ValueError("脚本超时必须为正整数秒。")
    limit = 600 if transport == "project_rpc" else subprocess_limit()
    if language == "r":
        limit = min(limit, 1800)
    return dict(transport=transport, requestedSec=requested, timeoutSec=min(requested, limit))


def describe(language, args, transport, *, launcher=None, image=None):
    spec = _deadline(language, args, transport)
    if transport == "host":
        spec["identity"] = launcher
    elif transport == "project_rpc":
        # Compare endpoint configuration only. Neither expose the URL nor claim an image identity.
        spec["identity"] = _digest(os.environ.get("SCIAUTO_SCIENCE_RPC_URL", "").strip())
    elif transport == "staged_docker":
        reference = image or selected_image(language)
        spec["identity"] = _digest(reference)
        match = re.search(r"(?:^|@)sha256:([0-9a-f]{64})$", reference)
        if match:
            spec["imageDigest"] = match[1]
    else:
        raise ValueError("未知科研执行环境。")
    return spec


def checked(ctx, language, args, transport, **details):
    current = describe(language, args, transport, **details)
    resume = getattr(ctx, "program_expected", None)
    reviewed = resume.get("execution") if resume else getattr(ctx, "program_execution", None)
    if reviewed is not None and current != reviewed:
        raise PermissionError("执行环境或超时已变化，请重新核对脚本。")
    if resume and transport != ("project_rpc" if resume["environment"] == "sandbox" else "host"):
        raise PermissionError("断点执行环境已变化，未自动切换。")
    return current["timeoutSec"]
