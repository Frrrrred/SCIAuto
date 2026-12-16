"""Read one verified bank's entity graph. Never bridge raw facts, IDs or attributes."""
from sciauto.privacy import redact
from . import hindsight_transport as wire


NODES = 80
EDGES = 320
LABEL = 64
_CONSOLE_TITLES = (
    b"<title>SCIAutoMemory</title>",
    b"<title>SCIAutoMemory Control Plane</title>",
    b"<title>Hindsight Control Plane</title>",  # Existing local installations.
)


def _invalid():
    raise wire.Upstream("SCIAutoMemory 图谱格式无效或不属于当前工程")


def _number(value, minimum=0):
    if type(value) is not int or not minimum <= value < 2**53:
        _invalid()
    return value


def _record(row, bank):
    if not isinstance(row, dict) or row.get("bank_id", bank) != bank:
        _invalid()
    return row


def _table(data, field, cap):
    rows = data.get(field)
    if not isinstance(rows, list) or len(rows) > cap:
        _invalid()
    return rows


def _rows(data, field, bank, cap):
    for row in _table(data, field, cap):
        yield _record(_record(row, bank).get("data"), bank)


def _key(value):
    if not isinstance(value, str) or not 0 < len(value) <= 512 or not value.isprintable():
        _invalid()
    return value


def _label(text):
    if not isinstance(text, str) or not text.strip() or not text.isprintable():
        _invalid()
    text = redact(text.strip())
    return text if len(text) <= LABEL else text[:LABEL-1] + "…"


def _nodes(data, bank):
    keys, nodes, clipped = {}, [], False
    for entry in _rows(data, "nodes", bank, NODES*2):
        key = _key(entry.get("id"))
        if key in keys:
            _invalid()
        label = _label(entry.get("label"))
        if entry["label"].strip() == key:
            _invalid()
        count = _number(entry.get("mentionCount"))
        if len(nodes) == NODES:
            clipped = True
            continue
        keys[key] = "n" + str(len(nodes))
        nodes.append(dict(id=keys[key], label=label, mentions=count))
        clipped |= label != entry["label"]
    return keys, nodes, clipped


def _edges(data, bank, keys):
    edges, clipped = [], False
    for entry in _rows(data, "edges", bank, NODES*NODES):
        source = keys.get(_key(entry.get("source")))
        target = keys.get(_key(entry.get("target")))
        weight = _number(entry.get("weight"))
        if source is None or target is None:
            clipped = True
            continue
        edges.append(dict(source=source, target=target, weight=weight))
    if len(edges) > EDGES:
        edges.sort(key=lambda e: e["weight"], reverse=True)
        return edges[:EDGES], True
    return edges, clipped


def _project(data, bank):
    if data is None:
        return dict(nodes=[], edges=[], totalEntities=0, totalEdges=0, truncated=False)
    _record(data, bank)
    _number(data.get("limit"), 1)
    entities = _number(data.get("total_entities"))
    links = _number(data.get("total_edges"))
    keys, nodes, clipped_nodes = _nodes(data, bank)
    edges, clipped_edges = _edges(data, bank, keys)
    return dict(nodes=nodes, edges=edges, totalEntities=entities, totalEdges=links,
                truncated=clipped_nodes or clipped_edges or len(nodes) != entities or len(edges) != links)


def _fields(obj, names):
    if not isinstance(obj, dict) or obj.keys() != set(names.split()):
        _invalid()


def _check_rows(graph):
    ids = set()
    for index, node in enumerate(_table(graph, "nodes", NODES)):
        _fields(node, "id label mentions")
        if node["id"] != f"n{index}" or _label(node["label"]) != node["label"]:
            _invalid()
        _number(node["mentions"])
        ids.add(node["id"])
    for edge in _table(graph, "edges", EDGES):
        _fields(edge, "source target weight")
        if _key(edge["source"]) not in ids or _key(edge["target"]) not in ids:
            _invalid()
        _number(edge["weight"])


def _check_counts(stats, graph):
    if stats is not None:
        _fields(stats, "documents facts pending failed")
        for count in stats.values():
            _number(count)
    _number(graph["totalEntities"])
    _number(graph["totalEdges"])


def checked(view, bank, port):
    """A paired host must speak the small projected protocol, never the upstream schema."""
    _fields(view, "bank port stats graph graphUnavailable consoleAvailable")
    if view["bank"] != bank or _number(view["port"]) != port:
        _invalid()
    stats, graph = view["stats"], view["graph"]
    _fields(graph, "nodes edges totalEntities totalEdges truncated")
    if any(type(flag) is not bool for flag in (graph["truncated"], view["graphUnavailable"], view["consoleAvailable"])):
        _invalid()
    if view["consoleAvailable"] and port != 8888:
        _invalid()
    _check_counts(stats, graph)
    _check_rows(graph)
    if (stats is None or view["graphUnavailable"]) and graph != _project(None, bank):
        _invalid()
    return view


def _console(send_scope):
    # The public shell is a distinct origin. Never send the API headers, bank or a cookie.
    try:
        with wire._connection(9999, "console") as conn:
            with send_scope():
                conn.request("GET", "/dashboard", headers={"Accept":"text/html", "Connection":"close"})
            with conn.getresponse() as response:
                mime = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
                if response.status != 200 or mime != "text/html":
                    return False
                page = response.read(128*1024)
                return any(title in page for title in _CONSOLE_TITLES)
    except (wire.Upstream, OSError):
        return False


def read(bank, data, send_scope):
    if not isinstance(data, dict) or data:
        wire._reject()
    port = wire.port()
    base = "/v1/default/banks/" + bank
    # Pin both reads to the same service. GraphData does not normally carry bank_id.
    stats = wire._stats(wire._exchange("stats", base+"/stats", None, send_scope, bound_port=port), bank)
    raw = None
    if stats is not None:
        path = base + f"/entities/graph?limit={NODES}&min_count=1"
        raw = wire._exchange("graph", path, None, send_scope, bound_port=port)
    return dict(bank=bank, port=port, stats=stats, graph=_project(raw, bank),
                graphUnavailable=stats is not None and raw is None,
                consoleAvailable=port == 8888 and _console(send_scope))
