"""Restore squeezed axes in the original array viewer's pixel readout."""

VIEWER = "assets/ArrayViewer-Xz7BNz3-.js"


def with_source_index(source):
    expression = b"n.index(r,s,a).join("
    if source.count(expression) != 1:
        raise ValueError("Unexpected array viewer coordinate interface")
    imported = b'import {sourceIndex} from "./sciauto-array-index.js";\n'
    return imported + source.replace(expression, b"sourceIndex(e.shape,n.index(r,s,a)).join(")
