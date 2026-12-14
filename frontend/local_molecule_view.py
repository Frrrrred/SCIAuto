"""Connect the original viewer's loaded structure to its local status line."""

VIEWER = "assets/MoleculeViewer-CmnpWh9h.js"


def with_structure_info(data):
    changes = (
        (b"function H6e({data:e,name:t})", b"function H6e({data:e,name:t,sciautoStructureInfo})"),
        (b"children:[Ne&&(0,q9.jsx)(T6e", b"children:[he?.structure&&sciautoStructureInfo?.(i.managers.structure.hierarchy.current.structures[0]?.cell.obj?.data),Ne&&(0,q9.jsx)(T6e"),
    )
    for before, after in changes:
        if data.count(before) != 1:
            raise ValueError("原分子查看器的接口已改变")
        data = data.replace(before, after)
    return data
