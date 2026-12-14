"""Display mesh measurements in the toolbar of the installed viewer."""

VIEWER = "assets/MeshViewer-BZ7Z3byB.js"


def with_measurements(source):
    fields = b"...Nm(e)"
    toolbar = b"(0,Sm.jsx)(m,{icon:c,label:_?l():s()"
    label = ('y.triangles>0&&(0,Sm.jsx)(d,{children:(0,Sm.jsx)("output",'
             '{"aria-label":"网格测量",children:y.summary})}),').encode()
    for anchor, replacement in (
        (fields, fields + b",summary:meshSummary(e,t.getSize(new W).toArray())"),
        (toolbar, label + toolbar),
    ):
        if source.count(anchor) != 1:
            raise ValueError("原网格查看器接口已改变")
        source = source.replace(anchor, replacement)
    return b'import {meshSummary} from "./sciauto-mesh-metrics.js";\n' + source
