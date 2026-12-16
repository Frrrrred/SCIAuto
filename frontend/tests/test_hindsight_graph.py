"""Synthetic Hindsight graphs over local and paired desktop transports."""
from contextlib import nullcontext
from http.client import HTTPConnection
import json
import os
from unittest import TestCase
from unittest.mock import MagicMock, patch

from frontend.tests import test_hindsight as local_fixture, test_hindsight_bridge as pair_fixture
from sciauto.contracts import DomainError
from workbench import hindsight_transport as transport, provenance


PATH = "/entities/graph?limit=80&min_count=1"
EMPTY = dict(nodes=[], edges=[], totalEntities=0, totalEdges=0, truncated=False)


def node(key, name, count=2, **extra):
    return dict(data=dict(id=key, label=name, mentionCount=count, facts=["raw fact"], **extra))


def edge(source, target, weight=1, **extra):
    return dict(data=dict(source=source, target=target, weight=weight, linkType="private relation", **extra))


def graph(**extra):
    base = dict(nodes=[node("secret-1", "IL-6"), node("secret-2", "分组 B", 4)],
                edges=[edge("secret-1", "secret-2", 3, document="raw note")],
                total_entities=2, total_edges=1, limit=80, text="private fact")
    return {**base, **extra}


class Graph(TestCase):
    def setUp(self):
        self.fx = local_fixture.Hindsight()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.fx.api.reply = self.reply
        self.payload = graph()
        self.code = 200

    def reply(self, path, payload):
        if path.endswith(PATH):
            return self.code, self.payload
        return self.fx.reply(path, payload)

    def test_current_bank_only_returns_short_labels_and_opaque_local_node_keys(self):
        bank = self.fx.call("enable")["bank"]
        base = "/v1/default/banks/" + bank
        result = self.fx.call("graph")
        self.assertEqual([item[:2] for item in self.fx.api.calls],
                         [("/health/ready", {}), (base+"/stats", {}), (base+PATH, {})])
        self.assertEqual(result, dict(
            bank=bank, port=self.fx.api.server_port, consoleAvailable=False, graphUnavailable=False,
            stats=dict(documents=1, facts=7, pending=2, failed=1),
            graph=dict(nodes=[dict(id="n0", label="IL-6", mentions=2),dict(id="n1",label="分组 B",mentions=4)],
                       edges=[dict(source="n0", target="n1", weight=3)],
                       totalEntities=2, totalEdges=1, truncated=False)))

    def test_empty_bank_skips_graph_and_old_api_exposes_only_safe_empty_state(self):
        bank = self.fx.call("enable")["bank"]
        self.fx.api.reply = lambda *_: (404, {"debug":"private"})
        result = self.fx.call("graph")
        self.assertIsNone(result["stats"])
        self.assertEqual(result["graph"], EMPTY)
        self.assertFalse(result["graphUnavailable"])
        self.assertEqual([p for p,*_ in self.fx.api.calls], ["/health/ready", "/v1/default/banks/"+bank+"/stats"])
        self.fx.api.reply = self.reply
        for self.code in (404,405,501):
            result = self.fx.call("graph")
            self.assertTrue(result["graphUnavailable"])
            self.assertEqual(result["graph"], EMPTY)
            self.assertEqual(result["stats"]["facts"], 7)

    def test_disabled_safe_mode_owner_pair_and_revocation_checks_run_before_reads(self):
        f = self.fx
        with self.assertRaises(DomainError):
            f.call("graph")
        bank = f.call("enable")["bank"]
        for params in ({"bank":bank},{"limit":1},{"url":"http://example.invalid"}):
            with self.assertRaises(DomainError):
                f.call("graph", **params)
            with self.assertRaises(DomainError):
                transport.request("graph", bank, params)
        f.lib.safe_mode = True
        with self.assertRaises(DomainError):
            f.call("graph")
        f.lib.safe_mode = False
        with patch.object(f.lib, "_host_pair", object(), create=True), self.assertRaises(DomainError):
            f.call("graph")
        with f.lib.selected(f.key) as (project, lease, _):
            with patch.object(f.lib, "_fixed_personal_path", project.path), self.assertRaises(PermissionError):
                f.call("graph")
            (project.path/"locked.txt").write_text("synthetic", encoding="utf8")
            provenance.ProvenanceLedger(project.path).set_blind_lock("locked.txt", reason="synthetic")
        with self.assertRaises(DomainError):
            f.call("graph")
        self.assertEqual(len(f.api.calls), 1)

    def test_revocation_after_stats_prevents_graph_and_after_graph_discards_labels(self):
        f = self.fx
        for stop_at in ("/stats",PATH):
            def reply(path, payload):
                if path.endswith(stop_at):
                    f.call("disable")
                return self.reply(path, payload)
            f.call("enable")
            f.api.reply = reply
            f.api.calls.clear()
            with self.assertRaises(DomainError):
                f.call("graph")
            self.assertTrue(f.api.calls[-1][0].endswith(stop_at))

    def test_failed_graph_endpoint_does_not_disable_management_or_mark_bank_offline(self):
        self.fx.call("enable")
        self.code = 500
        with self.assertRaises(DomainError):
            self.fx.call("graph")
        self.assertIs(self.fx.call("status")["connected"], True)
        self.code = 200
        self.assertEqual(self.fx.call("graph")["stats"]["facts"], 7)

    def test_invalid_or_unauthorized_graph_never_falls_back_or_echoes_secrets(self):
        f = self.fx
        bank = f.call("enable")["bank"]
        f.api.reply = lambda *_: (200,dict(bank_id="wrong", total_documents=1,total_nodes=1,
                                          pending_operations=0,failed_operations=0))
        with self.assertRaises(DomainError):
            f.call("graph")
        self.assertEqual(len(f.api.calls), 2)
        f.api.reply = self.reply
        for self.code in (401,403,302,500):
            with self.assertRaises(DomainError):
                f.call("graph")
        self.code = 200
        for self.payload in (graph(bank_id="wrong"), graph(total_entities=True), graph(total_edges=-1),
                             graph(limit=False), graph(nodes=[node("a","name",False)]),
                             graph(nodes=[node("x","a"),node("x","b")]),
                             graph(nodes=[node("a","private\x00b")]), graph(edges=[edge("secret-1","secret-2",True)]),
                             graph(nodes=[node("private-key", "private-key")]),
                             graph(edges=[edge("secret-1","secret-2",bank_id="wrong")]),
                             graph(nodes=[None]), graph(edges={}), b"x"*(2**20+1),
                             b'{"bank_id":"wrong","bank_id":"'+bank.encode()+b'",'+json.dumps(graph()).encode()[1:]):
            with self.subTest(kind=type(self.payload).__name__):
                with self.assertRaises(DomainError) as error:
                    f.call("graph")
                self.assertNotIn("private", str(error.exception))
                self.assertNotIn("synthetic-key", str(error.exception))

    def test_host_rejects_non_integer_counts_before_crossing_the_bridge(self):
        bank = self.fx.call("enable")["bank"]
        for self.payload in (graph(total_entities=True), graph(nodes=[node("key","group", False)]),
                             graph(edges=[edge("secret-1","secret-2",0.5)])):
            with self.assertRaises(DomainError):
                transport.request("graph", bank, {})

    def test_caps_labels_vertices_and_edges_without_changing_reported_totals(self):
        bank = self.fx.call("enable")["bank"]
        nodes = [node(str(i), "group-"+str(i)) for i in range(81)]
        nodes[0] = node("0", "实验"*80)
        edges = [edge(str(i),str(j),i+j+1) for i in range(26) for j in range(i+1,26)]
        self.payload = graph(bank_id=bank,nodes=nodes,edges=edges,total_entities=200,total_edges=len(edges))
        view = self.fx.call("graph")["graph"]
        self.assertTrue(view["truncated"])
        self.assertEqual((view["totalEntities"],view["totalEdges"]),(200,325))
        self.assertEqual((len(view["nodes"]),len(view["edges"])),(80,320))
        self.assertLessEqual(len(view["nodes"][0]["label"]),64)
        self.assertEqual(view["edges"][0]["weight"],50)
        self.payload = graph(total_entities=1, total_edges=0)
        self.assertTrue(self.fx.call("graph")["graph"]["truncated"])


class PairedGraph(TestCase):
    def test_pair_probes_the_hosts_public_console_even_before_a_bank_exists(self):
        fixture = pair_fixture.Paired()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        f = fixture.fx
        shell = MagicMock()
        page = MagicMock(status=200)
        page.read.return_value = b"<html><title>Hindsight Control Plane</title></html>"
        page.getheader.return_value = "text/html"
        shell.getresponse.return_value = nullcontext(page)
        def connection(host, port, timeout):
            self.assertEqual(host, "127.0.0.1")
            if port == 9999:
                return shell
            self.assertEqual(port, 8888)
            return HTTPConnection(host, f.api.server_port, timeout=timeout)
        with patch.dict(os.environ, SCIAUTO_HINDSIGHT_PORT="8888"), \
                patch.object(transport, "HTTPConnection", side_effect=connection):
            self.assertTrue(f.call("enable")["connected"])
            f.api.reply = lambda *_:(404,{})
            result = f.call("graph")
        self.assertIsNone(result["stats"])
        self.assertTrue(result["consoleAvailable"])
        self.assertEqual(shell.request.call_args.args, ("GET", "/dashboard"))
        self.assertNotIn("synthetic-key", str(shell.request.call_args))
        self.assertEqual(len(f.api.calls), 2)

    def test_real_pair_transfers_a_sanitized_graph_and_requires_management(self):
        fixture = pair_fixture.Paired()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        f = fixture.fx
        bank = f.call("enable")["bank"]
        f.api.reply = lambda path, data: (200, graph()) if path.endswith(PATH) else f.reply(path, data)
        result = f.call("graph")
        self.assertEqual(result["bank"], bank)
        self.assertEqual(result["graph"]["nodes"][0]["label"], "IL-6")
        self.assertNotIn("secret", str(result))
        self.assertNotIn("raw", str(result))
        self.assertFalse(result["consoleAvailable"])
        node = result["graph"]["nodes"][0]
        for unexpected in (dict(bank="another-bank"),dict(port=8888),dict(consoleAvailable=True),
                           dict(text="private note"),dict(stats=dict(result["stats"], facts=False)),
                           dict(graph=dict(result["graph"], nodes=[dict(node,text="raw")]))):
            with patch.object(fixture.pair, "hindsight", return_value={**result,**unexpected}), self.assertRaises(DomainError):
                f.call("graph")
        fixture.pair.allowed = frozenset({"one-model"})
        with self.assertRaises(PermissionError):
            fixture.pair.hindsight("graph", bank, {})


class Console(TestCase):
    def test_default_host_only_uses_public_dashboard_and_never_follows_a_redirect(self):
        bank = "sciauto-"+"1"*32
        title = b"<html><head><title>Hindsight Control Plane</title></head></html>"
        with patch.dict(os.environ, SCIAUTO_HINDSIGHT_API_KEY="synthetic-key", SCIAUTO_HINDSIGHT_PORT="8888"), \
                patch.object(transport, "HTTPConnection", autospec=HTTPConnection) as http:
            conn = http.return_value
            conn.sock = MagicMock()
            def response(status, raw):
                item = MagicMock(status=status)
                item.read.return_value = raw
                item.getheader.return_value = "text/html; charset=utf-8"
                return nullcontext(item)
            def check(reply):
                conn.getresponse.side_effect = [response(404, b""), reply]
                return transport.request("graph",bank,{})
            view = check(response(200,title))
            self.assertTrue(view["consoleAvailable"])
            self.assertIsNone(view["stats"])
            self.assertEqual(http.call_args.args[:2], ("127.0.0.1",9999))
            self.assertEqual(conn.request.call_args.args[:2], ("GET","/dashboard"))
            for marker in ("Authorization","synthetic-key",bank):
                self.assertNotIn(marker,str(conn.request.call_args))
            for reply in (response(302,title), response(200,b"<html>other service</html>"), TimeoutError()):
                self.assertFalse(check(reply)["consoleAvailable"])
            self.assertEqual(http.call_count, 8)
