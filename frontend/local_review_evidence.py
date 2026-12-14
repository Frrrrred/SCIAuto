"""Editable review claims with explicit assessments and immutable, scoped source links."""
import json

from local_bibliography import stamp
from local_public_library import dump, identity, one, text_field
from local_research import b64
import local_review_sources as sources
from workbench.project import Busy

VERDICTS = ("与原文冲突", "证据不足", "待判读", "支持")


def valid_revision(rev):
    if type(rev) is not int or rev < 0:
        raise ValueError("综述版本无效")


def rows_at(db, chat, rev):
    valid_revision(rev)
    if rev == 0:
        return []
    return json.loads(one(db, "SELECT rows FROM review_revisions WHERE chat=? AND rev=?", (chat, rev))[0])


def status(refs):
    decisions = {ref["decision"] for ref in refs}
    return next((result for result in VERDICTS if result in decisions), "缺少来源")


def view(db, desk, rev=None):
    events = [dict(row) for row in db.execute("SELECT rev,action,at FROM review_revisions WHERE chat=? ORDER BY rev",
                                              (desk.chat,))]
    latest = events[-1]["rev"] if events else 0
    selected = latest if rev is None else rev
    return dict(rev=selected, latest=latest, rows=rows_at(db, desk.chat, selected), events=events,
                books=sources.books(db, desk.lease.sid))


def select_row(rows, index):
    if type(index) is not int or not 0 <= index < len(rows):
        raise ValueError("请选择综述中的一条论断")
    return rows[index]


def edit_rows(rows, text):
    claims = [line.strip() for line in text_field(text, 12000).splitlines() if line.strip()]
    if len(claims) > 80 or len(set(claims)) != len(claims):
        raise ValueError("最多保存 80 条论断，每条独立成行且不可重复")
    previous = {row["claim"]: row for row in rows}
    return [previous.get(claim, dict(claim=claim, refs=[], status="缺少来源")) for claim in claims]


def assessment(decision, reason):
    if decision not in VERDICTS or not isinstance(reason, str) or len(reason) > 1200:
        raise ValueError("请选择有效判读并填写限定长度的理由")
    if decision != "待判读" and not reason.strip():
        raise ValueError("判读理由不能为空")
    return dict(decision=decision, reason=reason.strip())


def attach(db, desk, rows, index, key, page, anchor, decision, reason):
    row = select_row(rows, index)
    result = assessment(decision, reason)
    paper, block = sources.resolve(db, desk, key, page, sources.RECIPE, anchor)
    ref = dict(key=key, sha=paper["sha"], page=page, number=block["number"], anchor=anchor,
               recipe=sources.RECIPE, **result)
    refs = {item["anchor"]: item for item in row["refs"]}
    refs[anchor] = ref
    row.update(refs=list(refs.values()), status=status(refs.values()))
    return rows


def prior_request(db, chat, base):
    record = db.execute("SELECT request FROM review_revisions WHERE chat=? AND rev=?", (chat, base+1)).fetchone()
    return record[0] if record else None


def change(desk, base, action, values, mutate):
    valid_revision(base)
    request = identity(base, action, values)
    with sources.transaction(desk, True) as db:
        current = view(db, desk)
        if prior_request(db, desk.chat, base) == request:
            return current
        if current["rev"] != base:
            raise Busy("综述已更新，请重新打开最新版本")
        before = dump(current["rows"])
        after = dump(mutate(db, current["rows"]))
        if after != before:
            db.execute("INSERT INTO review_revisions VALUES(?,?,?,?,?,?)",
                       (desk.chat, base+1, request, after, action, stamp()))
        return view(db, desk)


class ReviewDesk:
    review_page = sources.page_blocks

    def review_state(self, rev=None):
        with sources.transaction(self) as db:
            return view(db, self, rev)

    def review_draft(self, base, text):
        return change(self, base, "保存综述", [text], lambda db, rows: edit_rows(rows, text))

    def review_bind(self, base, index, key, page, anchor, decision, reason):
        args = (index, key, page, anchor, decision, reason)
        return change(self, base, "保存来源判读", args, lambda db, rows: attach(db, self, rows, *args))

    def review_open(self, rev, index, anchor):
        with sources.transaction(self) as db:
            row = select_row(rows_at(db, self.chat, rev), index)
            ref = next((item for item in row["refs"] if item["anchor"] == anchor), None)
            if not ref:
                raise KeyError("本条论断没有该引文")
            paper, block = sources.resolve(db, self, ref["key"], ref["page"], ref["recipe"], anchor)
            if ref["sha"] != paper["sha"]:
                raise ValueError("综述引文的出版摘要不符")
            return ref | block | dict(pdf=b64(paper["data"]), source=json.loads(paper["receipt"])["url"])
