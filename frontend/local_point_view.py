"""Connect point picking to the original scene and retain linear vertex colors for point PLY."""

def with_point_inspector(source):
    changes = (
        (b"function i(){let e={indices:[],vertices:",
         b"function i(header){let e={pointColors:!header.elements.some(el=>el.name==='face'&&el.count>0),indices:[],vertices:"),
        (b"function l(e,t){let n=i(),a=/end_header", b"function l(e,t){let n=i(t),a=/end_header"),
        (b"function m(e,t){let n=i(),r=t.format", b"function m(e,t){let n=i(t),r=t.format"),
        (b"let t=o(c.type),r=s(c.type);_m.setRGB", b"let t=o(c.type),r=e.pointColors||s(c.type);_m.setRGB"),
        (b"if(e.colors.length>0){let r=n.color.type", b"if(e.colors.length>0){let r=e.pointColors?'float32':n.color.type"),
        (b"new Ca({size:n,vertexColors:r,color:r?", b"new Ca({size:n,vertexColors:r,toneMapped:!r,color:r?"),
        (b"...Nm(e)", b"pointRoot:e,...Nm(e)"),
        (b"y&&(0,Sm.jsxs)(p,{children:[", b"y?.points>0&&(0,Sm.jsx)(PointInspector,{root:y.pointRoot,controls:y.scene.controls}),y&&(0,Sm.jsxs)(p,{children:["),
    )
    for old, new in changes:
        if source.count(old) != 1:
            raise ValueError("原点云查看器接口已改变")
        source = source.replace(old, new)
    return b'import {PointInspector} from "./sciauto-point-inspector.js";\n' + source
