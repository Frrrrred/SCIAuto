"""Show the stored I/J/K dimensions alongside the original volume controls."""

VIEWER = "assets/VolumeViewer-C53yuTYk.js"
LAZY_DECODERS = {"assets/blosc-DEOJs6D5.js", "assets/lz4-BFJkNc3o.js", "assets/zstd-CGD_7wnU.js"}


def with_dimensions(data):
    ready = b"r.status===`ready`&&(0,c_.jsxs)(d,{children:["
    if data.count(ready) != 1:
        raise ValueError("原体数据查看器接口已改变")
    status = ('(0,c_.jsx)(l,{children:(0,c_.jsx)(`output`,{"aria-label":"体素维度",'
              'children:"I × J × K　"+Array.from(r.nv.volumes[0].hdr.dims.slice(1,4)).join(" × ")})}),')
    return data.replace(ready, ready + status.encode())
