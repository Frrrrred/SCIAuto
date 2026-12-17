"""Bounded, candidate-only links for an explicitly rechecked experiment snapshot."""
from os.path import normcase

from workbench import experiment_comparison
from workbench.project_recovery_records import scope_key
import local_manuscript_package as packages
import local_research_impact as impact
import local_vectors


LIMIT = 64


def _positive(value):
    if type(value) is not int or not 0 < value < 2**31:
        raise ValueError
    return value


def _document(row):
    kind = row["kind"]
    if kind not in ("typ", "tex"):
        raise ValueError
    return kind, _positive(row["rev"])


def _image(row):
    local_vectors.identifier(row["id"])
    local_vectors.identifier(row["version"])
    return dict(id=row["id"], version=row["version"])


def _declarations(snapshot):
    return {(node["id"], role, normcase(path)): (path, digest)
            for node in snapshot["nodes"] for role in ("input", "output")
            for path, digest in node[role + "s"].items()}


def _unique_attachments(attachments):
    # Bindings carry an image ID, but no attachment name or version. The
    # public projection must not imply which of two different SVGs was cited.
    versions = {}
    for item in attachments:
        image = item["id"]
        version = None if item["ambiguous"] else item["version"]
        if versions.setdefault(image, version) != version:
            versions[image] = None
    return (image for image, version in versions.items() if version is not None)


class _Projection:
    """Retain a claim only when the projected attachments still identify its output."""

    def __init__(self, saved, live):
        self.changed = set(live["changedNodes"])
        self.saved = _declarations(saved)
        self.live = _declarations(live)
        self.visible = {}
        self.attached = set()
        self.sources = {}
        self.partial = False

    def _rows(self, items, project, limit=LIMIT):
        if not isinstance(items, list):
            self.partial = True
            return []
        self.partial |= len(items) > limit
        result = []
        for item in items[:limit]:
            try:
                result.append(project(item))
            except (KeyError, TypeError, ValueError):
                self.partial = True
        return result

    def _path(self, row):
        path = normcase(row["path"])
        key = row["node"], row["role"], path
        declared, digest = self.saved[key]
        if self.live[key] != (declared, digest) or normcase(row["declaredPath"]) != path:
            raise ValueError
        if not experiment_comparison.public_path(declared):
            raise ValueError
        return declared

    def _figure(self, row):
        image = _image(row)
        node = experiment_comparison.public_node(row["node"])
        role, affected = row["role"], row["affected"]
        if type(affected) is not bool or image["id"] in self.visible:
            raise ValueError
        # A reconciled adoption may explain a file difference, but does not
        # prove that the original experiment or its runtime is unchanged.
        result = dict(image, node=node, role=role, path=self._path(row),
                      affected=affected or (role == "output" and node in self.changed))
        self.visible[image["id"]] = result
        return result

    def _attachment(self, row):
        image = _image(row)
        if image["id"] not in self.visible or type(row["ambiguous"]) is not bool:
            raise ValueError
        self.partial |= row["ambiguous"]
        # An older saved SVG can refer to a different version of the current figure.
        return dict(image, ambiguous=row["ambiguous"])

    def _reviewed(self, row):
        if "numericReview" not in row:
            return False
        review = row["numericReview"]
        if not isinstance(review, dict):
            self.partial = True
            return False
        unlinked = review.get("unlinked")
        if type(unlinked) is not int or unlinked < 0 or type(review.get("partial")) is not bool:
            self.partial = True
            return False
        self.partial |= review["partial"] or unlinked > 0
        return True

    def _manuscript(self, row):
        kind, rev = _document(row)
        attachments = self._rows(row["attachments"], self._attachment)
        if not attachments:
            raise ValueError
        if self._reviewed(row) and len(attachments) == len(row["attachments"]):
            self.attached.update((kind, rev, image) for image in _unique_attachments(attachments))
        return dict(kind=kind, rev=rev, attachments=attachments)

    def _source_index(self, kind, rev, name):
        # Number only the retained chapters in this response. A filename and
        # its hash would both reveal more than the positions need.
        packages.path_parts(name)
        if not name.lower().endswith("." + kind):
            raise ValueError
        sources = self.sources.setdefault((kind, rev), {})
        return sources.setdefault(name, len(sources) + 1)

    def _claim(self, row):
        kind, rev = _document(row)
        image = row["figureId"]
        if (kind, rev, image) not in self.attached:
            raise ValueError
        source = self.visible[image]
        if source["role"] != "output" or normcase(source["path"]) != normcase(row["path"]):
            raise ValueError
        line, column = _positive(row["line"]), _positive(row["column"])
        return dict(figureId=image, kind=kind, rev=rev, line=line, column=column,
                    sourceIndex=self._source_index(kind, rev, row["file"]))

    def result(self, raw):
        figures = self._rows(raw["figures"], self._figure)
        manuscripts = self._rows(raw["manuscripts"], self._manuscript, limit=2)
        claims = self._rows(raw["bindings"], self._claim)
        return dict(partial=self.partial or raw["partial"] is not False,
                    figures=figures, manuscripts=manuscripts, claims=claims)


def links(ctx, saved, live, trace):
    """The caller owns the scoped checkpoint and revalidates fileCheck before publication."""
    project, lease, jobs, chat, scope = ctx
    identity = {key: saved[key] for key in ("workflowId", "workflowRevision")}
    if scope != scope_key(lease, chat) or any(live[key] != value for key, value in identity.items()):
        raise ValueError("实验版本与当前会话不匹配。")
    # Snapshot capture adds environment drift after computing file evidence.
    # Share the original FileCheck so newly touched files participate in the final recheck.
    observed = dict(trace, changedNodes=live["changedNodes"], changes=live["changes"])
    evidence = dict(identity, checkedAt=live.get("checkedAt"))
    raw = impact.associated_results(project, lease, jobs, chat, evidence, observed, version_scoped=True)
    return _Projection(saved, live).result(raw)
