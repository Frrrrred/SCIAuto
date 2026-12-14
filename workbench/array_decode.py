"""Decode a selected numeric or complex array from verified bytes or mmap; preserve the file's logical axes."""
import io
import json
import math
import sys
import zipfile

if __package__:
    from .archive_budget import ArchiveBudget
else:
    from archive_budget import ArchiveBudget

LIMIT = 256 * 1024 * 1024
STREAM_LIMIT = 16 * 1024 * 1024 * 1024
MAX_MEMBERS = 2048
MAX_SIDE = 64
COMPLEX_MODES = ("magnitude", "phase", "real", "imag")


def choose(names, options):
    if not names:
        raise ValueError("未找到可预览的数值数组")
    if len(names) > MAX_MEMBERS or len(set(names)) != len(names):
        raise ValueError("数据集目录超限或名称重复")
    name = options.get("dataset", names[0])
    if name not in names:
        raise ValueError("所选数据集不存在")
    return name


def wire_number(value):
    value = value.item() if hasattr(value, "item") else value
    if isinstance(value, int) and abs(value) > 2**53 - 1:
        return str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return "NaN" if math.isnan(value) else "+Inf" if value > 0 else "-Inf"
    return value


def coordinates(n):
    count = min(n, MAX_SIDE)
    return [i * (n - 1) // max(1, count - 1) for i in range(count)]


class InvalidIndex(ValueError):
    pass


class UnsupportedArray(ValueError):
    pass


def read_collection(names, options, reader):
    selected = choose(names, options)
    candidates = [selected] if "dataset" in options else names
    first_error = None
    for name in candidates:
        try:
            return name, reader(name)
        except InvalidIndex:
            raise
        except (ValueError, OSError, EOFError, zipfile.BadZipFile) as error:
            if first_error is None:
                first_error = str(error)
    return selected, {"ok": False, "memberError": first_error}


def leading_index(options, shape):
    dims = shape[:-2]
    index = options.get("index", [0] * len(dims))
    if isinstance(index, list) and len(index) == 1 and len(dims) != 1 and type(index[0]) is int:
        flat = index[0]
        if 0 <= flat < math.prod(dims):
            index = [0] * len(dims)
            for axis in reversed(range(len(dims))):
                flat, index[axis] = divmod(flat, dims[axis])
    if not isinstance(index, list) or len(index) != len(dims):
        raise InvalidIndex("前导轴索引数量与所选数据集不符")
    for i, n in zip(index, dims):
        if type(i) is not int or not (0 <= i < n or (n == 0 and i == 0)):
            raise InvalidIndex("所选前导轴索引超出范围")
    return index


def color_levels(grid):
    def numeric(v):
        if v in ("NaN", "+Inf", "-Inf"):
            return None
        return int(v) if isinstance(v, str) else v
    values = [[numeric(v) for v in row] for row in grid]
    finite = [v for row in values for v in row if v is not None]
    if not finite:
        return values
    low, high = min(finite), max(finite)
    span = high - low
    def scale(v):
        if v is None or not span:
            return None if v is None else 0
        if isinstance(span, float) and math.isinf(span):
            return (v/2-low/2)/(high/2-low/2)
        return (v-low)/span
    return [[scale(v) for v in row] for row in values]


def _complex_mode(options):
    mode = str(options.get("complexView") or "magnitude").strip().lower()
    if mode not in COMPLEX_MODES:
        raise ValueError(f"不支持的复数视图模式: {mode}")
    return mode


def _project_complex_values(values, mode):
    import numpy as np
    arr = np.asarray(values)
    if mode == "magnitude":
        return np.abs(arr)
    if mode == "phase":
        return np.angle(arr)
    if mode == "real":
        return np.real(arr)
    return np.imag(arr)


def npy_summary(array, *, complex_mode=None, sampled_only=False):
    """Compatibility statistics over the member (or strided sample for >256 MiB mmap)."""
    import numpy as np
    flat = array.ravel(order="K")
    if sampled_only and flat.size > 2_097_152:
        stride = max(1, flat.size // 1_048_576)
        flat = flat[::stride]
    minimum = maximum = None
    count = 0
    parts = []
    for start in range(0, flat.size, 65536):
        block = flat[start:start+65536]
        if complex_mode:
            block = _project_complex_values(block, complex_mode)
        finite = block[np.isfinite(block)]
        if finite.size:
            low, high = finite.min().item(), finite.max().item()
            minimum = low if minimum is None else min(low, minimum)
            maximum = high if maximum is None else max(high, maximum)
            count += finite.size
            magnitude = max(abs(low), abs(high))
            mean = (finite.astype("float64")/magnitude).mean().item()*magnitude if magnitude else 0.0
            parts.append((mean, finite.size))
    if count:
        magnitude = max(abs(minimum), abs(maximum))
        mean = max(-1, min(1, math.fsum((v/magnitude)*(n/count) for v,n in parts)))*magnitude if magnitude else 0.0
    else:
        mean = None
    return {"nanCount":int(flat.size-count), "statsScope":"sampled" if sampled_only else "dataset",
            "stats":{"min":wire_number(minimum),"max":wire_number(maximum),"mean":mean}}


def preview(array, options, *, reverse=False, order=None, logical=False, allow_complex=True):
    dtype = array.dtype
    is_complex = dtype.kind == "c" and dtype.itemsize in (8, 16)
    if is_complex and not allow_complex:
        raise UnsupportedArray("当前集合默认仅预览实数、整数与布尔成员（可显式开启复数模/相视图）")
    if not is_complex and (dtype.kind not in "biuf" or dtype.itemsize > 8):
        raise UnsupportedArray("仅支持布尔、整数、实数与复数数组")
    c_mode = _complex_mode(options) if is_complex else None
    shape = tuple(reversed(array.shape)) if reverse else array.shape
    index = leading_index(options, shape)

    rows = coordinates(shape[-2] if len(shape) >= 2 else 1)
    cols = coordinates(shape[-1] if shape else 1)
    if 0 in shape:
        rows = cols = []
    grid = []
    for r in rows:
        if not shape:
            values = [array[()]]
        elif len(shape) == 1:
            values = array[cols]
        else:
            key = (*index, r, cols)
            values = array[key[::-1] if reverse else key]
        if c_mode:
            values = _project_complex_values(values, c_mode)
        grid.append([bool(v) if logical else wire_number(v) for v in values])
    counts = {name: sum(row.count(name) for row in grid) for name in ("NaN", "+Inf", "-Inf")}
    res = {"shape": list(shape), "dtype": "|b1" if logical else dtype.str, "order": order, "index": index,
           "slice": grid, "sampleCoordinates": {"rows": rows, "cols": cols},
           "nonfinite": counts, "nonfiniteScope": "displayed", "levels": color_levels(grid)}
    if is_complex:
        res["isComplex"] = True
        res["complexView"] = c_mode
        res["availableComplexViews"] = list(COMPLEX_MODES)
    return res


def npy(stream, length, options, *, allow_complex=True):
    import numpy as np
    fmt = np.lib.format
    version = fmt.read_magic(stream)
    if version not in ((1, 0), (2, 0), (3, 0)):
        raise ValueError("不支持的 NPY 版本")
    read_header = fmt.read_array_header_1_0 if version == (1, 0) else fmt.read_array_header_2_0
    shape, fortran, dtype = read_header(stream)
    is_complex = dtype.kind == "c" and dtype.itemsize in (8, 16)
    if dtype.kind not in "biuf" and not (allow_complex and is_complex):
        raise UnsupportedArray("NPY 仅支持实数、复数、整数和布尔数组")
    if any(n < 0 for n in shape):
        raise ValueError("无效 NPY 形状")
    size = math.prod(shape) * dtype.itemsize
    if size > LIMIT or size != length - stream.tell():
        raise ValueError("NPY 长度与声明的形状不符或超过容量上限")
    raw = stream.read(size)
    order = "F" if fortran else "C"
    array = np.frombuffer(raw, dtype=dtype).reshape(shape, order=order)
    c_mode = _complex_mode(options) if is_complex else None
    return {**preview(array, options, order=order, allow_complex=allow_complex),
            **npy_summary(array, complex_mode=c_mode)}


def npy_mmap(mm, length, options):
    import numpy as np
    fmt = np.lib.format
    head_stream = io.BytesIO(bytes(mm[:min(length, 65536)]))
    version = fmt.read_magic(head_stream)
    if version not in ((1, 0), (2, 0), (3, 0)):
        raise ValueError("不支持的 NPY 版本")
    read_header = fmt.read_array_header_1_0 if version == (1, 0) else fmt.read_array_header_2_0
    shape, fortran, dtype = read_header(head_stream)
    hdr_end = head_stream.tell()
    is_complex = dtype.kind == "c" and dtype.itemsize in (8, 16)
    if dtype.kind not in "biuf" and not is_complex:
        raise UnsupportedArray("NPY 流式预览仅支持实数、复数、整数和布尔数组")
    if any(n < 0 for n in shape):
        raise ValueError("无效 NPY 形状")
    size = math.prod(shape) * dtype.itemsize
    if size > STREAM_LIMIT or size != length - hdr_end:
        raise ValueError("NPY 文件长度与声明的形状不符")
    order = "F" if fortran else "C"
    array = np.ndarray(shape, dtype=dtype, buffer=mm, offset=hdr_end, order=order)
    c_mode = _complex_mode(options) if is_complex else None
    return {**preview(array, options, order=order, allow_complex=True),
            **npy_summary(array, complex_mode=c_mode, sampled_only=True),
            "streamed": True}


def storage_attributes(attrs):
    import numpy as np
    result = {}
    for key in ("_FillValue","missing_value","scale_factor","add_offset","units","_Unsigned"):
        if key not in attrs:
            continue
        value = np.asarray(attrs[key])
        if value.size > 16:
            continue
        def scalar(x):
            return bytes(x).decode("utf8", "replace")[:128] if isinstance(x, bytes) else wire_number(x)
        if value.dtype.kind in "bifuSU":
            result[key] = scalar(value.item()) if value.size == 1 else [scalar(x) for x in value.flat]
    return result


def hdf(stream, options, matlab, netcdf=False):
    import h5py
    allow_c = bool(options.get("complexView")) if matlab else True
    with h5py.File(stream, "r") as f:
        names = []
        visited = 0

        def walk(group, prefix, ancestors):
            nonlocal visited
            for label in group:
                visited += 1
                if visited > MAX_MEMBERS or len(ancestors) > 32:
                    raise ValueError("HDF5 数据集目录超限")
                if matlab and label.startswith("#") or not isinstance(group.get(label, getlink=True), h5py.HardLink):
                    continue
                child = group[label]
                path = prefix + "/" + label
                if isinstance(child, h5py.Group):
                    if child.id not in ancestors:
                        walk(child, path, ancestors | {child.id})
                elif isinstance(child, h5py.Dataset) and child.shape is not None and (child.dtype.kind in "biuf" or (allow_c and child.dtype.kind == "c")):
                    if child.external or child.is_virtual or (child.chunks and math.prod(child.chunks)*child.dtype.itemsize > LIMIT):
                        continue
                    if matlab and child.attrs.get("MATLAB_class") not in (
                        b"single", b"double", b"int8", b"uint8", b"int16", b"uint16",
                        b"int32", b"uint32", b"int64", b"uint64", b"logical"):
                        continue
                    if matlab and child.attrs.get("MATLAB_empty", 0):
                        continue
                    names.append(path)

        walk(f, "", {f.id})
        name = choose(names, options)
        return names, name, {**preview(f[name], options, reverse=matlab,
                                        logical=matlab and f[name].attrs.get("MATLAB_class")==b"logical",
                                        allow_complex=allow_c),
                             "keys": list(f.keys()), **({"storageAttributes":storage_attributes(f[name].attrs)} if netcdf else {})}


def decode_mmap(mm, length, extension, options):
    kind = extension.lstrip(".")
    if kind == "npy":
        if "dataset" in options:
            raise ValueError("单个 NPY 文件没有命名数据集")
        info = npy_mmap(mm, length, options)
        return {"category": "array", "format": "npy", "arrays": [], "dataset": None, **info}
    raise ValueError(f"超过 256 MiB 的 {kind.upper()} 文件请通过专用 NPY/MRC 流式通道打开")


def decode(raw, extension, options):
    if len(raw) > LIMIT:
        raise ValueError("数组超过 256 MiB 预览上限")
    stream = io.BytesIO(raw)
    names, name = [], None
    kind = extension.lstrip(".")
    if kind == "npy":
        if "dataset" in options:
            raise ValueError("单个 NPY 文件没有命名数据集")
        info = npy(stream, len(raw), options, allow_complex=True)
    elif kind == "npz":
        allow_npz_c = bool(options.get("complexView"))
        budget = ArchiveBudget(members=MAX_MEMBERS, expanded=LIMIT, container=LIMIT)
        if not budget.inspect(stream):
            raise ValueError("NPZ 文件不是有效的 ZIP 归档")
        with zipfile.ZipFile(stream) as z:
            budget.preflight(z.infolist())
            if len(set(z.namelist())) != len(z.infolist()):
                raise ValueError("NPZ 目录含重复成员")
            names = [m.filename for m in z.infolist() if m.filename.endswith(".npy")]
            def read_member(key):
                member = z.getinfo(key)
                if member.file_size > LIMIT:
                    raise UnsupportedArray("NPZ 成员超过预览上限")
                with z.open(member) as entry:
                    return npy(entry, member.file_size, options, allow_complex=allow_npz_c)
            name, info = read_collection(names, options, read_member)
    elif kind == "mat" and not raw.startswith(b"MATLAB 7.3 MAT-file"):
        from scipy.io import loadmat, whosmat
        allow_mat_c = bool(options.get("complexView"))
        classes = {"double":8,"single":4,"logical":1, **{t+str(w):w//8 for t in ("uint","int") for w in (8,16,32,64)}}
        if allow_mat_c:
            classes["complex"] = 16
        all_whos = whosmat(stream)
        meta = [(n, shape, t) for n, shape, t in all_whos if t in classes or (allow_mat_c and "complex" in str(t).lower())]
        names = [n for n, _, _ in meta]
        def read_variable(key):
            _, shape, t = meta[names.index(key)]
            item_b = classes.get(t, 16)
            if math.prod(shape)*item_b > LIMIT:
                raise UnsupportedArray("MAT 变量超过预览上限")
            stream.seek(0)
            array = loadmat(stream, variable_names=[key], squeeze_me=False)[key]
            return preview(array, options, logical=t=="logical", allow_complex=allow_mat_c)
        name, info = read_collection(names, options, read_variable)
        info["keys"] = names
    elif kind == "nc" and raw.startswith(b"CDF"):
        from scipy.io import netcdf_file
        with netcdf_file(stream, "r", mmap=False) as f:
            names = [n for n, v in f.variables.items() if v.data.dtype.kind in "biufc"]
            name = choose(names, options)
            variable = f.variables[name]
            info = {**preview(variable.data, options, allow_complex=True), "storageAttributes":storage_attributes(variable._attributes)}
    else:
        names, name, info = hdf(stream, options, matlab=kind=="mat", netcdf=kind=="nc")
    return {"category":"array", "format": "hdf5" if kind in ("h5","hdf5") else kind,
            "arrays":names, "dataset":name, **info}


if __name__ == "__main__":
    try:
        data = decode(sys.stdin.buffer.read(LIMIT+1), sys.argv[1], json.loads(sys.argv[2]))
        print(json.dumps(data, allow_nan=False))
    except Exception as exc:
        sys.exit(str(exc)[:300] or type(exc).__name__)
