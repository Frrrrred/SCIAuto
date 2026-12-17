"""Read-only impact projections over temporary projects and synthetic local data."""
import base64
from contextlib import contextmanager
from copy import deepcopy
import json
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_research_impact as plots, test_workflow_publication as paper
from workbench import agent_tools, dag_executor as dag, experiment_snapshot, runtime_paths
from workbench.project_recovery_records import scope_key
import local_research_impact as impact


class ExperimentLinks(TestCase):
    def setUp(self):
        self.enterContext(patch.object(runtime_paths, "execution_python", return_value=sys.executable))

    def project(self, fixture):
        case = fixture()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def inspect(self, case, *, saved=None):
        from local_experiment_links import links
        with case.lib.lane_reader(case.pid) as (project, lease, jobs), \
                patch.object(agent_tools, "execute_tool", side_effect=AssertionError("unexpected replay")):
            state = dag.load_workflow_state(case.root, "series", include_relay=False)
            trace = {}
            live = experiment_snapshot.capture(project, state, dag.workflow_revision(state), trace=trace)
            self.assertIn(live["status"], ("verified", "changed"), live["reason"])
            ctx = project, lease, jobs, case.chat, scope_key(lease, case.chat)
            original = deepcopy((live, trace["changedNodes"], trace["changes"]))
            transaction = project.transaction

            @contextmanager
            def read_only(_project, *, write=False):
                self.assertFalse(write)
                with transaction() as db:
                    before = db.total_changes
                    yield db
                    self.assertEqual(db.total_changes, before)

            with patch.object(type(project), "transaction", read_only):
                result = links(ctx, saved or live, live, trace)
            self.assertEqual((live, trace["changedNodes"], trace["changes"]), original)
            with project.transaction() as db:
                experiment_snapshot.check_publication(db, state, trace)
            return result, live

    def test_only_same_chat_declared_output_and_historical_attachment_version(self):
        case = self.project(plots.Impact)
        case.run_analysis()
        image = case.plot()
        case.save(image)
        other = case.lib.new_chat(case.pid)["id"]
        with patch.object(case, "chat", other):
            foreign = case.plot(intent="b")
            case.save(foreign)
        case.lib.save_vector(case.pid, image["id"], image["version"], image["svg"].replace("#2563a5", "red"))
        current = case.lib.vector_image(case.pid, image["id"])
        self.assertNotEqual(current["version"], image["version"])
        before = case.output.read_bytes(), case.src.read_bytes()
        result, saved = self.inspect(case)
        self.assertEqual(result, dict(partial=False, claims=[],
            figures=[dict(id=image["id"], version=current["version"], node="means", role="output",
                          path="means.csv", affected=False)],
            manuscripts=[dict(kind="typ", rev=1, attachments=[
                dict(id=image["id"], version=image["version"], ambiguous=False)])]))
        self.assertEqual(before, (case.output.read_bytes(), case.src.read_bytes()))
        self.assertNotIn(foreign["id"], json.dumps(result))
        with patch.object(runtime_paths, "python_launcher_stamp", return_value="d"*64):
            changed, live = self.inspect(case, saved=saved)
        self.assertIn("environment", {row["role"] for row in live["changes"]})
        self.assertTrue(changed["figures"][0]["affected"])
        case.src.write_bytes(before[1]+b"4,10\n")
        self.assertTrue(self.inspect(case, saved=saved)[0]["figures"][0]["affected"])

    def test_adopted_chart_and_only_explicit_bindings_without_manuscript_text(self):
        case = self.project(paper.Publication)
        case.create()
        chart = case.accept(case.chart())
        draft = case.desk()
        draft["package"]["files"]["appendix.typ"] = "\n"*len(draft["source"].splitlines()) + "Private note. Slope = 2.00."
        source = draft["source"] + '\nPrivate note. Slope = 2.00.\nSlope = 2.\n#include "appendix.typ"'
        case.lib.save_draft(case.pid, case.chat, "typ", 1, dict(source=source, package=draft["package"]))
        args = dict(kind="typ", rev=2, names=["chart.svg"])
        fixture = base64.b64encode(b"%PDF-1.7\nfixture\n%%EOF\n").decode()
        with patch("local_research.compile_snapshot", return_value=dict(ok=True, pdf=fixture)):
            preview = case.release("paper-preview", **args)["preview"]
        self.assertEqual(preview["claims"]["count"], 3)
        case.release("paper-apply", **args, reviewId=preview["reviewId"], pdfSha256=preview["pdfSha256"],
                     claimsChecked=True, claimBindings=[0, 2])
        before = case.desk()
        with patch.object(runtime_paths, "python_launcher_stamp", return_value="e"*64):
            result, live = self.inspect(case)
        self.assertIn("means", live["changedNodes"])
        linked = next(row for row in result["figures"] if row["id"] == chart["id"])
        self.assertTrue(linked["affected"])
        self.assertTrue(result["partial"])
        hit = preview["claims"]["hits"][0]
        self.assertEqual(result["claims"], [dict(figureId=chart["id"], kind="typ", rev=3, sourceIndex=index,
                                                line=hit["line"], column=hit["column"]) for index in (1, 2)])
        self.assertEqual(case.desk()["source"], before["source"])
        for text in ("Private", "Slope", "chart.svg", "references.bib", "main.typ", "appendix.typ", "literal", "dataSha256"):
            self.assertNotIn(text, json.dumps(result))


class Projection(TestCase):
    def setUp(self):
        lease = SimpleNamespace(project="test", sid="actor", generation=1)
        self.ctx = object(), lease, object(), "chat", scope_key(lease, "chat")
        self.live = dict(workflowId="series", workflowRevision="a"*64, status="verified",
                         nodes=[dict(id="means", inputs={"data.csv": "0"*64}, outputs={"means.csv": "1"*64})],
                         changedNodes=[], changes=[])
        self.trace = dict(changedNodes=[], changes=[], fileCheck=object())
        self.figure = dict(id="a"*32, version="b"*32, path="means.csv", declaredPath="means.csv",
                           node="means", role="output", affected=False)
        self.attachment = dict(id="a"*32, version="b"*32, ambiguous=False, name="private.svg")
        self.doc = dict(kind="typ", rev=1, attachments=[self.attachment],
                        numericReview=dict(partial=False, unlinked=0))
        self.claim = dict(kind="typ", rev=1, file="main.typ", path="means.csv", figureId="a"*32, line=2, column=7)
        self.raw = dict(figures=[self.figure], manuscripts=[self.doc], bindings=[self.claim], partial=False)

    def project(self, **overrides):
        from local_experiment_links import links
        raw = self.raw | overrides
        prior = deepcopy(raw)
        with patch.object(impact, "associated_results", return_value=raw):
            result = links(self.ctx, self.live, self.live, self.trace)
        self.assertEqual(raw, prior)
        return result

    def test_malformed_or_wrong_origin_never_published_and_no_orphan_records(self):
        for change in (dict(id="not an id"), dict(version="x"*32), dict(node="outside"),
                       dict(role="input"), dict(affected="false"), dict(path="private.csv"),
                       dict(declaredPath="private.csv")):
            with self.subTest(change=change):
                self.assertEqual(self.project(figures=[self.figure | change]),
                                 dict(figures=[], manuscripts=[], claims=[], partial=True))

    def test_ambiguity_invalid_revisions_and_unbound_positions_cannot_look_reviewed(self):
        for doc in (dict(kind="private"), dict(rev=True), dict(rev=-1),
                    dict(attachments=[self.attachment | dict(id="f"*32)]),
                    dict(attachments=[self.attachment | dict(ambiguous=True)])):
            with self.subTest(doc=doc):
                result = self.project(manuscripts=[self.doc | doc])
                self.assertTrue(result["partial"])
                self.assertEqual(result["claims"], [])
        for change in (dict(figureId="f"*32), dict(rev=2), dict(line=True), dict(column=0), dict(line=2**31),
                       dict(path="private.csv"), dict(kind="tex")):
            with self.subTest(change=change):
                self.assertEqual(self.project(bindings=[self.claim | change])["claims"], [])

    def test_bounded_results_and_original_partial_status(self):
        figures = [self.figure | dict(id=f"{n:032x}") for n in range(1000)]
        result = self.project(figures=figures)
        self.assertTrue(result["partial"])
        self.assertEqual(len(result["figures"]), 64)
        self.assertTrue(self.project(partial=True)["partial"])
        attachments = [self.attachment | dict(version=f"{n:032x}") for n in range(1000)]
        result = self.project(manuscripts=[self.doc | dict(attachments=attachments)])
        self.assertTrue(result["partial"])
        self.assertEqual(len(result["manuscripts"][0]["attachments"]), 64)
        self.assertEqual(result["claims"], [])
        result = self.project(bindings=[self.claim | dict(line=n+1) for n in range(1000)])
        self.assertTrue(result["partial"])
        self.assertEqual(len(result["claims"]), 64)
        self.assertFalse(self.project(bindings=[self.claim | dict(line=n+1) for n in range(64)])["partial"])
        self.assertTrue(self.project(bindings=None)["partial"])

    def test_source_index_is_local_to_each_document_and_uses_valid_claims_in_order(self):
        appendix = self.claim | dict(file="章节/私密附录.typ")
        tex = self.claim | dict(kind="tex", file="private.tex")
        report = self.project(manuscripts=[self.doc, self.doc | dict(kind="tex")],
                              bindings=[appendix, self.claim, appendix | dict(line=4), tex])
        self.assertFalse(report["partial"])
        self.assertEqual([c["sourceIndex"] for c in report["claims"]], [1, 2, 1, 1])
        self.assertNotIn("私密", json.dumps(report, ensure_ascii=False))
        self.assertNotIn("private.tex", json.dumps(report))
        self.assertEqual(self.project()["claims"][0]["sourceIndex"], 1)
        missing = dict(self.claim)
        missing.pop("file")
        invalid = [missing] + [self.claim | dict(file=name) for name in ("", None, "../unsafe.typ", "private.pdf", "bad.tex")]
        report = self.project(bindings=invalid + [appendix])
        self.assertTrue(report["partial"])
        self.assertEqual([c["sourceIndex"] for c in report["claims"]], [1])

    def test_review_alone_reports_unresolved_or_invalid_evidence_without_bindings(self):
        for review in ("private", dict(partial=False, unlinked=-1), dict(partial=False, unlinked=1),
                       dict(partial=True, unlinked=0), dict(partial=0, unlinked=0), dict(partial=False, unlinked=True)):
            with self.subTest(review=review):
                report = self.project(manuscripts=[self.doc | dict(numericReview=review)], bindings=[])
                self.assertIs(report["partial"], True)
                self.assertEqual(report["claims"], [])
                self.assertEqual(len(report["manuscripts"]), 1)
        self.assertIs(self.project(bindings=[])["partial"], False)

    def test_absent_review_is_distinct_from_missing_or_ambiguous_evidence(self):
        doc = dict(kind="typ", rev=1, attachments=[self.attachment])
        result = self.project(manuscripts=[doc], bindings=[])
        self.assertFalse(result["partial"])
        self.assertEqual(result["claims"], [])
        other = self.attachment | dict(version="c"*32, name="other.svg")
        for item in (doc, self.doc | dict(numericReview="private"),
                     self.doc | dict(numericReview=dict(partial=False, unlinked=-1)),
                     self.doc | dict(numericReview=dict(partial="no", unlinked=0)),
                     self.doc | dict(attachments=[self.attachment, other]),
                     self.doc | dict(attachments=[self.attachment, other | dict(ambiguous=True)]),
                     self.doc | dict(attachments=[self.attachment, {}])):
            with self.subTest(item=item):
                report = self.project(manuscripts=[item])
                self.assertTrue(report["partial"])
                self.assertFalse(report["claims"])
        result = self.project(manuscripts=[self.doc | dict(attachments=[other])])
        self.assertFalse(result["partial"])
        self.assertEqual(len(result["claims"]), 1)

    def test_scope_or_revision_mismatch_stops_before_a_link_read(self):
        from local_experiment_links import links
        with patch.object(impact, "associated_results", side_effect=AssertionError("not entitled")):
            with self.assertRaises(ValueError):
                links((*self.ctx[:-1], "stale"), self.live, self.live, self.trace)
            with self.assertRaises(ValueError):
                links(self.ctx, self.live, self.live | dict(workflowRevision="b"*64), self.trace)

    def test_wrong_declared_digest_and_internal_paths_are_excluded(self):
        from local_experiment_links import links
        for path, digest in (("means.csv", "e"*64), (".sciauto/hidden", "1"*64)):
            raw = self.raw | dict(figures=[self.figure | dict(path=path, declaredPath=path)])
            saved = self.live | dict(nodes=[dict(id="means", inputs={}, outputs={path: "1"*64})])
            live = self.live | dict(nodes=[dict(id="means", inputs={}, outputs={path: digest})])
            with self.subTest(path=path), patch.object(impact, "associated_results", return_value=raw):
                result = links(self.ctx, saved, live, self.trace)
                self.assertEqual(result, dict(partial=True, figures=[], manuscripts=[], claims=[]))

    def test_environment_impact_is_overlaid_without_changing_trace_or_inputs(self):
        from local_experiment_links import links
        changes = [dict(node="means", role="environment", path="", status="changed")]
        live = self.live | dict(status="changed", changedNodes=["means"], changes=changes)
        source = self.figure | dict(id="c"*32, role="input", path="data.csv", declaredPath="data.csv")
        with patch.object(impact, "associated_results", return_value=self.raw | dict(figures=[self.figure, source])) as read:
            result = links(self.ctx, self.live, live, self.trace)
        trace = read.call_args.args[-1]
        self.assertTrue(read.call_args.kwargs["version_scoped"])
        self.assertEqual(trace["changes"], changes)
        self.assertEqual(trace["changedNodes"], ["means"])
        self.assertIs(trace["fileCheck"], self.trace["fileCheck"])
        self.assertEqual(self.trace["changedNodes"], [])
        self.assertEqual([item["affected"] for item in result["figures"]], [True, False])
