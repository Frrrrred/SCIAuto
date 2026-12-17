"""Serve orthogonal slices from the authorized byte sequence or mmap of a scientific volume."""
from collections import OrderedDict
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import subprocess
from threading import Lock
from uuid import uuid4

from . import volume_decode
from .column_notebook import resolve_notebook_runtime

_CACHE = OrderedDict()
_LOCK = Lock()
_CACHE_BYTES = 128 * 1024 * 1024
STREAM_LIMIT = 16 * 1024 * 1024 * 1024  # 16 GiB mmap ceiling


def _decoder_output(raw,kind):
    rt = resolve_notebook_runtime()
    cli = rt["cli"]
    image = rt["image"]
    container = "sciauto-volume-" + uuid4().hex
    command = [*cli,"run","--rm","--name",container,"--pull","never","-i","--network","none",
               "--read-only","--user","65534:65534","--cap-drop","ALL","--security-opt=no-new-privileges",
               "--memory","1536m","--pids-limit","96","-e","OPENBLAS_NUM_THREADS=1",
               image,"python3","-I","-B","-c",Path(volume_decode.__file__).read_text("utf8"),kind]
    try:
        result=subprocess.run(command,input=raw,capture_output=True,timeout=45)
    except subprocess.TimeoutExpired:
        subprocess.run([*cli,"rm","-f",container],capture_output=True,timeout=15)
        raise ValueError("Offline volume decoder timed out")
    if result.returncode:
        reason=result.stderr.decode("utf8","replace").strip()[-350:]
        raise ValueError("Offline volume decoder: "+(reason or "no result"))
    return result.stdout


def _image_decode(raw,kind):
    import numpy as np
    stream=io.BytesIO(_decoder_output(raw,kind))
    meta=json.loads(stream.readline(8192))
    data=np.load(stream,allow_pickle=False)
    return data,meta


def _load(raw,kind):
    if len(raw)>volume_decode.LIMIT:
        raise ValueError("Volume preview input exceeds 256 MiB")
    key=(kind,hashlib.sha256(raw).digest())
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    try:
        value=volume_decode.decode(raw,kind)
    except ModuleNotFoundError:
        value=_image_decode(raw,kind)
    except (OSError,EOFError,TypeError,NotImplementedError,RuntimeError) as exc:
        raise ValueError("Volume decoding failed: "+str(exc)) from exc
    if value[0].nbytes<=_CACHE_BYTES:
        with _LOCK:
            _CACHE[key]=value
            while sum(array.nbytes for array,_ in _CACHE.values())>_CACHE_BYTES or len(_CACHE)>12:
                _CACHE.popitem(last=False)
    return value


def _mrc_mmap(mm):
    import numpy as np
    if len(mm) < 1024:
        raise ValueError("Incomplete MRC header")
    hdr = bytes(mm[:1024])
    formats = {0: "i1", 1: "i2", 2: "f4", 6: "u2", 12: "f2"}
    order = ">" if hdr[212:214] == b"\x11\x11" else "<"
    nc, nr, ns, mode = struct.unpack_from(order + "4i", hdr)
    mapping = struct.unpack_from(order + "3i", hdr, 64)
    if mode not in formats or min(nc, nr, ns) < 1 or sorted(mapping) != [1, 2, 3]:
        raise ValueError("Unsupported MRC dimensions, axis mapping or voxel mode")
    dtype = np.dtype(order + formats[mode])
    extra = struct.unpack_from(order + "i", hdr, 92)[0]
    size = nc * nr * ns * dtype.itemsize
    if extra < 0 or size > STREAM_LIMIT or 1024 + extra + size > len(mm):
        raise ValueError("MRC voxel payload incomplete or exceeds the streaming limit")
    stored = np.ndarray((ns, nr, nc), dtype=dtype, buffer=mm, offset=1024 + extra)
    axes = (mapping[2], mapping[1], mapping[0])
    data = stored.transpose(tuple(axes.index(i) for i in (1, 2, 3)))
    counts = struct.unpack_from(order + "3i", hdr, 28)
    lengths = struct.unpack_from(order + "3f", hdr, 40)
    steps = [length / count if count > 0 and length > 0 else None for length, count in zip(lengths, counts)]
    angles = struct.unpack_from(order + "3f", hdr, 52)
    origin = np.asarray(struct.unpack_from(order + "3f", hdr, 196))
    affine = None
    if all(v is not None for v in steps) and all(0 < a < 180 for a in angles):
        alpha, beta, gamma = map(math.radians, angles)
        x, y, z = steps
        cy = (math.cos(alpha) - math.cos(beta) * math.cos(gamma)) / math.sin(gamma)
        cz2 = 1 - math.cos(beta) ** 2 - cy ** 2
        if cz2 <= 0:
            raise ValueError("Invalid MRC cell angles")
        basis = np.array([[x, y * math.cos(gamma), z * math.cos(beta)], [0, y * math.sin(gamma), z * cy], [0, 0, z * math.sqrt(cz2)]])
        if not origin.any():
            starts = struct.unpack_from(order + "3i", hdr, 16)
            origin = basis @ np.array([starts[mapping.index(i)] for i in (1, 2, 3)])
        affine = (np.eye(4))
        affine[:3, :3] = basis
        affine[:3, 3] = origin
        affine = affine.tolist()
    return data, dict(format="mrc", unit="Å", spacing=steps, voxelSpacingAngstrom=steps, worldSpace="XYZ", affine=affine, streamed=True)


def _nifti_mmap(mm):
    import numpy as np
    header=bytes(mm[:544])
    try:
        meta=volume_decode.nifti_header(header)
    except ModuleNotFoundError:
        meta=json.loads(_decoder_output(header,"nifti-header"))
    dtype=np.dtype(meta.pop("dtype"))
    shape=tuple(meta.pop("shape"))
    offset=meta.pop("offset")
    total=math.prod(shape)*dtype.itemsize
    if len(shape) not in (3,4) or offset<348 or total>STREAM_LIMIT or offset+total>len(mm):
        raise ValueError("NIfTI payload incomplete or unsupported rank")
    return np.ndarray(shape,dtype=dtype,buffer=mm,offset=offset,order="F"),meta


def _index(options,key,extent,default):
    i=options.get(key,default)
    if type(i) is not int or not 0<=i<extent:
        from .plot_data import DataError
        raise DataError("切面或时间帧索引超出范围："+key)
    return i


_VOLUME_STATS_CACHE: dict[tuple, dict | None] = {}
_JS_SAFE_INTEGER = 2**53 - 1


def _integer_extrema(voxels, no_scale):
    # Preserve exact integer extrema until the JSON/JavaScript range check is complete.
    low, high = int(voxels.min()), int(voxels.max())
    if no_scale and (low < -_JS_SAFE_INTEGER or high > _JS_SAFE_INTEGER):
        from .plot_data import DataError
        raise DataError("当前帧体素超出浏览器安全整数范围，无法准确预览。请使用支持 64 位整数的工具读取原始数据。")
    return float(low), float(high)


def _compute_exact_frame_stats(voxels, slope, inter):
    import numpy as np
    if voxels.size == 0:
        return None
    no_scale = (slope, inter) == (1, 0)
    if np.issubdtype(voxels.dtype, np.integer):
        count = int(voxels.size)
        raw_min, raw_max = _integer_extrema(voxels, no_scale)
        raw_sum = float(voxels.sum(dtype=np.float64))
        if no_scale:
            low, high, total = raw_min, raw_max, raw_sum
        else:
            s = float(slope)
            b = float(inter)
            a1, a2 = raw_min * s + b, raw_max * s + b
            low, high = (a1, a2) if a1 <= a2 else (a2, a1)
            total = raw_sum * s + count * b
        if all(math.isfinite(v) for v in (low, high, total)):
            return {"min": low, "max": high, "mean": total / count, "finiteCount": count, "scope": "full-frame"}

    if np.issubdtype(voxels.dtype, np.floating):
        raw_sum = float(voxels.sum(dtype=np.float64))
        if math.isfinite(raw_sum):
            count = int(voxels.size)
            raw_min = float(voxels.min())
            raw_max = float(voxels.max())
            if no_scale:
                low, high, total = raw_min, raw_max, raw_sum
            else:
                s = float(slope)
                b = float(inter)
                a1, a2 = raw_min * s + b, raw_max * s + b
                low, high = (a1, a2) if a1 <= a2 else (a2, a1)
                total = raw_sum * s + count * b
            if math.isfinite(low) and math.isfinite(high) and math.isfinite(total):
                return {"min": low, "max": high, "mean": total / count, "finiteCount": count, "scope": "full-frame"}

    # Iterate memory-order slabs without flattening a strided/Fortran array into a full copy.
    step = max(1, (2 * 1024 * 1024) // max(8, voxels.dtype.itemsize))
    count = 0
    low, high, mean = math.inf, -math.inf, 0.0
    for chunk in np.nditer(voxels, flags=["external_loop", "buffered"], order="K", buffersize=step):
        with np.errstate(over="ignore", invalid="ignore"):
            vals = chunk if no_scale else np.asarray(chunk, dtype=np.float64) * slope + inter
        finite = vals[np.isfinite(vals)]
        if not finite.size:
            continue
        lower, upper = float(finite.min()), float(finite.max())
        low, high = min(low, lower), max(high, upper)
        magnitude = max(abs(lower), abs(upper))
        block_mean = float(np.mean(finite / magnitude, dtype=np.float64)) * magnitude if magnitude else 0.0
        combined = count + int(finite.size)
        mean = mean * (count / combined) + block_mean * (finite.size / combined)
        count = combined
    return {"min": low, "max": high, "mean": mean, "finiteCount": count, "scope": "full-frame"} if count else None


def _frame_stats(voxels, slope, inter, frame, stats_key, verify_version):
    # Only the file reader can provide a verified content identity.
    key = (stats_key, voxels.shape, voxels.dtype.str, frame, slope, inter)
    with _LOCK:
        hit = stats_key is not None and key in _VOLUME_STATS_CACHE
        stats = _VOLUME_STATS_CACHE.get(key) if hit else None
    if not hit:
        stats = _compute_exact_frame_stats(voxels, slope, inter)
    # A mapped source may change during scanning. Validate before publishing even to the cache.
    if verify_version:
        verify_version()
    if not hit and stats_key is not None:
        with _LOCK:
            if len(_VOLUME_STATS_CACHE) >= 16:
                _VOLUME_STATS_CACHE.clear()
            _VOLUME_STATS_CACHE[key] = stats
    return dict(stats) if stats else None


def _render_volume_slices(data, meta, options, *, strided_stats=False, stats_key=None, verify_version=None):
    import numpy as np
    frames=data.shape[3] if data.ndim==4 else 1
    frame=_index(options,"frame",frames,0)
    voxels=data[:,:,:,frame] if data.ndim==4 else data
    dims=voxels.shape
    indices=[_index(options,"slice"+key,dims[i],dims[i]//2) for i,key in enumerate("XYZ")]
    x,y,z=indices
    planes={"xy":np.asarray(voxels[:,:,z]).T,"xz":np.asarray(voxels[:,y,:]).T,"yz":np.asarray(voxels[x,:,:]).T}
    def intensity(v):
        if np.isfinite(v): return float(v) if isinstance(v, np.floating) else (int(v) if isinstance(v, np.integer) else v)
        return "NaN" if np.isnan(v) else "+Inf" if v>0 else "-Inf"
    slope,inter=meta.get("scale",(1,0))
    def physical(part):
        return part if (slope,inter)==(1,0) else np.asarray(part,dtype=np.float64)*slope+inter
    sampled={}
    coords={}
    for name,plane in planes.items():
        height,width=plane.shape
        cols=np.unique(np.linspace(0,width-1,min(width,64),dtype=int))
        rows=np.unique(np.linspace(0,height-1,min(height,64),dtype=int))
        sub = physical(plane[np.ix_(rows, cols)])
        sampled[name] = sub.tolist() if np.isfinite(sub).all() else [[intensity(v) for v in row] for row in sub.tolist()]
        coords[name] = {"cols": cols.tolist(), "rows": rows.tolist()}
    selected = intensity(np.asarray(physical(voxels[x,y,z])).item())
    stats = _frame_stats(voxels, slope, inter, frame, stats_key, verify_version)
    return dict(meta,category="volume",dimensions=list(dims),frames=frames,frame=frame,
                selectedValue=selected,
                sliceIndices=dict(zip("xyz",indices)),slices=sampled,sampleCoordinates=coords,stats=stats)


def inspect_mmap(mm, kind, options, *, stats_key=None, verify_version=None):
    from .plot_data import DataError
    try:
        if kind == "mrc":
            data, meta = _mrc_mmap(mm)
        elif kind == "nifti":
            data, meta = _nifti_mmap(mm)
        else:
            raise ValueError("Streaming mmap preview currently supports MRC and uncompressed NIfTI volumes")
        if any(v is not None and (not math.isfinite(v) or v <= 0) for v in meta["spacing"]):
            raise ValueError("Invalid voxel spacing")
        if meta["affine"] is not None and not all(math.isfinite(v) for row in meta["affine"] for v in row):
            raise ValueError("Invalid world transform")
    except (ValueError, OSError, RuntimeError, ImportError) as error:
        raise DataError(f"{kind.upper()} 体数据流式解码失败：{str(error)[:300]}") from error
    return _render_volume_slices(data, meta, options, strided_stats=True,
                                 stats_key=stats_key, verify_version=verify_version)


def inspect(raw,kind,options, *, stats_key=None):
    from .plot_data import DataError
    if kind=="dicom" and raw[128:132]!=b"DICM":
        raise DataError("DICOM 文件缺少 DICM 文件头，请选择完整的 Part 10 图像。")
    try:
        data,meta=_load(raw,kind)
    except (ValueError,OSError,RuntimeError,ImportError) as error:
        raise DataError(f"{kind.upper()} 体数据解码失败：{str(error)[:300]}") from error
    return _render_volume_slices(data, meta, options, strided_stats=False, stats_key=stats_key)
