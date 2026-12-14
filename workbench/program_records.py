"""Small, interpreter-independent checkpoint envelope. Never decode the body here."""


def _sci_counts(mode, sequence, completed, total):
    if type(total) is not int or not 1 <= total <= 2147483647:
        raise ValueError("total must be a positive integer up to 2147483647")
    if type(completed) is not int or not 0 <= completed <= total:
        raise ValueError("completed must be an integer between 0 and total")
    if mode == "batches" and completed != sequence:
        raise ValueError("Batch count does not match the checkpoint sequence")
    return f"{sequence} {mode} {completed} {total}\n".encode()


def _sci_header(header, identity):
    import re

    match = re.fullmatch(rb"SCI([12]) ([0-9a-f]+) ([0-9a-f]+) ([1-9][0-9]{0,9})"
                         rb"(?: (batches|manual) ([0-9]{1,10}) ([0-9]{1,10}))?", header)
    if not match or (match[1] == b"2") != bool(match[5]):
        raise ValueError("断点格式无效。请检查原文件或使用新的断点名称。")
    if match[2].decode() != identity:
        raise ValueError("代码、语言或输入已改变。请恢复原条件继续，或换用新的断点名称重新计算。")
    return match


def _sci_unpack(data, identity, limit, language="python"):
    import hashlib

    header, _, body = data.partition(b"\n")
    if len(header) > 256 or not body or len(body) > limit:
        raise ValueError("断点文件无效或同名文件已存在。原文件已保留，请使用新的断点名称。")
    match = _sci_header(header, identity)
    sequence = int(match[4])
    mode, completed, total = "manual", None, None
    # R supplies md5sum. This detects corruption, not authorization.
    digest = hashlib.sha256() if language == "python" else hashlib.md5(usedforsecurity=False)
    if match[5]:
        mode, completed, total = match[5].decode(), int(match[6]), int(match[7])
        digest.update(_sci_counts(mode, sequence, completed, total))
    digest.update(body)
    if match[3].decode() != digest.hexdigest():
        raise ValueError("断点文件校验失败。已停止读取，请检查文件或使用新的断点名称。")
    return body, dict(sequence=sequence, mode=mode, completed=completed, total=total)
