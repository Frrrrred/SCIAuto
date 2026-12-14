"""Use original node identities when folding branches in the bundled tree viewer."""

def with_tree_folds(data):
    changes = (
        (b"function Si(e,t){", b"function Si(e,t,folds){"),
        (b"for(let t=e.children.length-1;t>=0;--t)i.push([e.children[t],a])",
         b"for(let t=childCount(e,folds)-1;t>=0;--t)i.push([e.children[t],a])"),
        (b"n[e].children.length>0||(c[e]=d.length,d.push(e))",
         b"childCount(n[e],folds)>0||(c[e]=d.length,d.push(e))"),
        (b"n[e].children.length>0&&(c[e]=(l[e]+u[e])/2)",
         b"childCount(n[e],folds)>0&&(c[e]=(l[e]+u[e])/2)"),
        (b"o=(0,A.useMemo)(()=>Si(e,t),[e,t])",
         b"[folds,toggle]=useTreeFolds(),o=(0,A.useMemo)(()=>Si(e,t,folds),[e,t,folds]),"
         b"summary=(0,A.useMemo)(()=>tipLabel(o,folds,Yt),[o,folds])"),
        (b"i&&(t.children.length===0||n&&(t.support||t.name))&&x.push(e)", b"i&&x.push(e)"),
        (b'role:`img`,"aria-label":Yt({count:o.leaves.length.toLocaleString()})',
         'role:`group`,"aria-roledescription":"系统发育树","aria-label":summary'.encode()),
        (b"(0,Y.jsx)(`text`,{x:h(o.x[e])-3,y:g(o.y[e])-3,textAnchor:`end`,fontSize:10,"
         b"className:`fill-muted-foreground`,children:t.support||t.name},e)",
         b"branchMarker(e,t,h(o.x[e]),g(o.y[e]),n,folds.has(t),toggle)"),
    )
    for old, new in changes:
        if data.count(old) != 1:
            raise ValueError("原系统树查看器接口已改变")
        data = data.replace(old, new)
    return (b'import {childCount,tipLabel} from "./sciauto-tree-folding.js";\n'
            b'import {useTreeFolds,branchMarker} from "./sciauto-tree-branches.js";\n' + data)
