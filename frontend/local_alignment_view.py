"""Bind the rectangular selection to the original alignment canvas."""

VIEWER = "assets/SequenceViewer-BkuViMGg.js"


def with_selection(data):
    start = b"return(0,Y.jsxs)(`div`,{className:`relative min-h-0 flex-1`,children:[(0,Y.jsx)(`div`,{ref:r,role:`img`"
    end = b"style:{width:o.width,height:o.height}})]})}var $=18"
    changes = (
        (start, b"const selection=useAlignmentSelection(e.sequences,{left:f,top:Q,cw:X,ch:Z,rows:c,cols:l},o);"
         + b"return(0,Y.jsxs)(Y.Fragment,{children:[(0,Y.jsxs)(`div`,{className:`relative min-h-0 flex-1`,children:[(0,Y.jsx)(`div`,{ref:r,...selection.events,role:`img`"),
        (end, b"style:{width:o.width,height:o.height}}),selection.overlay]}),selection.details]})}var $=18"),
        (b"(hi,{alignment:w,scheme:e,onHover:x})", b"(hi,{alignment:w,scheme:e,onHover:x},i)"),
    )
    for old, new in changes:
        if data.count(old) != 1:
            raise ValueError("原比对画布的接口已改变")
        data = data.replace(old, new)
    return b'import {useAlignmentSelection} from "./sciauto-alignment.js";\n' + data
