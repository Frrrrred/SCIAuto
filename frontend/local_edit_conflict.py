"""Compare a draft with the current bytes at a previously opened project path."""
import hmac
import json
import local_members as members
from workbench import file_diff
from workbench.project import Busy


class ChangedFile(Busy):
    def __init__(self):
        super().__init__("文件已在其他窗口或磁盘更改，请核对差异")


def origin(editor, path, filekey):
    lease = editor.lease
    fields = ["file-edit", lease.project, lease.sid, lease.generation, editor.table, editor.chat, path, filekey]
    stamp = hmac.digest(editor.secret, json.dumps(fields).encode(), "sha256").hex()
    return {"filekey":filekey, "stamp":stamp}


def compare(editor, path, original, draft):
    proof = origin(editor, path, original["filekey"])
    if not hmac.compare_digest(proof["stamp"], original["stamp"]):
        raise PermissionError("请重新打开工程文件")
    with members.current_scope(editor.project, path) as (fd, key, directory, stat):
        if directory:
            raise Busy("原文件位置现在是目录，请保留草稿并重新选择")
        members.exact_path(fd, path)
        raw = members.read_text(fd,stat,limit=file_diff.MAX_EDIT_BYTES)
        after = file_diff.encoded_large(raw, draft)
        item = members.reference(editor.secret, editor.lease, path, key, False, stat)
        return {"item":item, "text":raw.decode("utf-8-sig"), "sha":file_diff.digest(raw),
                "replaced":key != original["filekey"], "diff":file_diff.changes(raw, after)}
