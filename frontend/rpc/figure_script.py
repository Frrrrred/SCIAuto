"""Run explicit plotting requests through the offline analysis engine and its ledger."""
from hashlib import sha256

from workbench import python_analysis
from workbench.notebook_png import decode_png


class FigureEngine:
    IMAGE = python_analysis.IMAGE
    PROFILE = python_analysis.PROFILE
    # The transport also carries bounded text, metadata, and possible diagnostics.
    BUDGET = python_analysis.LIMIT // 2

    @classmethod
    def figures(cls, images):
        if not isinstance(images, list):
            raise ValueError("缺少绘图内核的图像列表")
        budget = cls.BUDGET
        for encoded in images:
            raw = decode_png(encoded, budget)
            if raw is None or len(encoded) > budget:
                raise ValueError("绘图内核返回的 PNG 无效或过大")
            budget -= len(encoded)
            yield {"png": encoded, "sha256": sha256(raw).hexdigest()}

    @classmethod
    def run(cls, data, code, guard):
        request = dict(data=data, code=code, figureBudget=cls.BUDGET)
        result = python_analysis.execute_kernel(request, guard, cls.IMAGE)
        if result.get("status") not in ("ok", "error"):
            raise ValueError("未收到绘图内核运行状态")
        figures = list(cls.figures(result.get("images"))) if result["status"] == "ok" else []
        return dict(status=result["status"], figures=figures, error=result.get("error"),
                    output=result.get("output", {}), truncated=bool(result.get("truncated")))


def _failure(result):
    if result is None:
        return "运行尚未确认，请用同一运行标识检查结果"
    if result["status"] == "ok":
        if result["figures"]:
            return ""
        return "图像超过回执限额，请缩小尺寸或降低分辨率" if result.get("truncated") else "脚本未显示 PNG，请检查绘图代码"
    error = result.get("error") or {}
    line = error.get("line")
    prefix = f"第 {line} 行 · " if line else ""
    return prefix + (error.get("message") or result.get("message") or "绘图运行失败")


def _receipt(record):
    error = _failure(record["result"])
    result = record["result"] or {}
    output = result.get("output", {})
    return dict(ok=not error, status=result.get("status","pending"), intent=record["intent"],
                codeSha=record["codeSha"], figures=result.get("figures", []), stdout=output.get("stdout",""),
                stderr=output.get("stderr",""), display=output.get("display",""),
                truncated=bool(result.get("truncated")), error=error)


def run_figure_script(lib, key, args):
    from local_python_analysis import Analysis

    class FigureRun(Analysis):
        table = "figure_cells"
        engine = FigureEngine

    chat = args.get("chat")
    if not isinstance(chat, str) or not chat.strip():
        raise ValueError("请选择绘图会话")
    with lib.selected(key) as scope:
        record = FigureRun(scope, chat).run("", None, args.get("code"), args.get("intent"))
        return _receipt(record)
