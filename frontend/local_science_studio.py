"""Unified StudioWorkspace 8-category scientific format parser."""
import hashlib
import mmap
import os
from pathlib import Path
import struct
import xml.etree.ElementTree as ET
import zipfile

from workbench import agent_tools, science_sequences
from workbench.plot_data import DataError

CATEGORY_BY_EXT = {
    ".mrc": "volume", ".map": "volume", ".rec": "volume", ".nii": "volume", ".dcm": "volume", ".dicom": "volume",
    ".pdb": "molecule", ".ent": "molecule", ".cif": "molecule", ".mmcif": "molecule", ".sdf": "molecule", ".mol": "molecule", ".xyz": "molecule",
    ".ply": "point-cloud", ".pcd": "point-cloud",
    ".stl": "mesh", ".obj": "mesh", ".vtk": "mesh",
    ".npy": "array", ".npz": "array", ".h5": "array", ".hdf5": "array", ".mat": "array", ".nc": "array",
    ".fasta": "alignment", ".fa": "alignment", ".afa": "alignment", ".faa": "alignment", ".fna": "alignment", ".aln": "alignment", ".clustal": "alignment",
    ".nwk": "tree", ".tre": "tree", ".newick": "tree",
    ".xlsx": "office", ".docx": "office", ".pptx": "office", ".drawio": "office",
    ".csv": "table", ".tsv": "table", ".sav": "table", ".zsav": "table",
}


def detect_scientific_category(path_str):
    low = str(path_str or "").strip().lower()
    if low.endswith(".nii.gz"):
        return "volume"
    return CATEGORY_BY_EXT.get(Path(low).suffix.lower())


_LAZY_MOLECULE_ATTRS = {
    "_parse_cif_molecule": "parse_cif_molecule",
    "_parse_pdb_models_and_altloc": "parse_pdb_models_and_altloc",
    "_infer_spatial_bonds": "infer_spatial_bonds",
    "_cif_tokens": "cif_tokens",
}


def __getattr__(name: str):
    target = _LAZY_MOLECULE_ATTRS.get(name)
    if target is not None:
        from workbench import science_molecules

        return getattr(science_molecules, target)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _parse_molecule(text: str, ext: str, options: dict | None = None):
    from workbench import science_molecules

    return science_molecules.parse_molecule(text, ext, options)


def _parse_office_or_drawio(raw: bytes, ext: str, options: dict | None = None):
    from workbench import science_molecules

    return science_molecules.parse_office_or_drawio(raw, ext, options)


def _verify_stream_sha(stream, expected_sha: str | None) -> None:
    if expected_sha is None:
        return
    stream.seek(0)
    if hashlib.file_digest(stream, "sha256").hexdigest() != expected_sha:
        raise DataError("附件版本已变；请选择当前版本。")
    stream.seek(0)


def _stream_version(stream):
    stat = os.fstat(stream.fileno())
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _inspect_open_stream(stream, size: int, rel_posix: str, opts: dict, *, expected_sha: str | None = None):
    from workbench.volume_decode import LIMIT

    cat = detect_scientific_category(rel_posix)
    if cat in ("volume", "array") and size > LIMIT:
        if cat == "volume":
            version = _stream_version(stream)
        _verify_stream_sha(stream, expected_sha)
        low = rel_posix.lower()
        ext = Path(rel_posix).suffix.lower()
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            if cat == "volume":
                from workbench import science_volumes

                if low.endswith(".nii.gz"):
                    raise DataError("压缩 NIfTI 超过 256 MiB，请选择未压缩的 .nii 查看流式切片")
                kind = "nifti" if low.endswith(".nii") else "dicom" if ext in (".dcm", ".dicom") else "mrc"

                def verify_version():
                    if _stream_version(stream) != version:
                        raise DataError("体数据在读取时发生变化，请重新选择。")

                # A same-size overwrite can preserve both timestamps on Windows. Only a
                # verified digest permits sharing statistics across mapped reads.
                stats_key = (expected_sha, version) if expected_sha is not None else None
                out = science_volumes.inspect_mmap(mm, kind, opts, stats_key=stats_key, verify_version=verify_version)
                if expected_sha:
                    out["sourceSha256"] = expected_sha
            else:
                from workbench import array_decode

                try:
                    out = array_decode.decode_mmap(mm, size, ext, opts)
                except Exception as error:
                    raise DataError(f"{ext.upper()} 流式数组解码失败：{str(error)[:300]}") from error
        return {"ok": True, "path": rel_posix, **out}
    return _inspect_bytes(stream.read(LIMIT + 1), rel_posix, opts, expected_sha=expected_sha)


def _resolve_file(project_root, rel_path):
    target, rel_posix = agent_tools.resolve_workspace_path(project_root, rel_path)
    if not target.is_file() and "/" not in rel_posix:
        uploads_dir = Path(project_root) / "uploads"
        if uploads_dir.is_dir():
            suffix = f"-{target.name}".casefold()
            matches = sorted(
                (p for p in uploads_dir.iterdir() if p.is_file() and p.name.casefold().endswith(suffix)),
                key=lambda p: p.stat().st_mtime_ns,
                reverse=True,
            )
            if len(matches) > 1:
                raise DataError("存在多个同名附件，请选择具体的暂存版本。")
            if matches:
                target, rel_posix = agent_tools.resolve_workspace_path(project_root, f"uploads/{matches[0].name}")
    if not target.is_file():
        raise ValueError(f"科学数据文件不存在: {rel_posix}")
    return target, rel_posix


def inspect_workspace_file(project_root, rel_path, options=None, *, expected_sha=None):
    opts = dict(options or {})
    target, rel_posix = _resolve_file(project_root, rel_path)
    if detect_scientific_category(rel_posix):
        st = target.stat()
        with target.open("rb") as stream:
            return _inspect_open_stream(stream, st.st_size, rel_posix, opts, expected_sha=expected_sha)
    return _inspect_bytes(target.read_bytes(), rel_posix, opts)


def _inspect_bytes(raw, rel_posix, opts, *, expected_sha=None):
    raw_sha = hashlib.sha256(raw).hexdigest()
    if expected_sha is not None and raw_sha != expected_sha:
        raise DataError("附件版本已变；请选择当前版本。")
    from workbench.volume_decode import LIMIT

    if len(raw) > LIMIT:
        raise DataError("科学预览文件超过 256 MiB")
    cat = detect_scientific_category(rel_posix)
    if not cat:
        raise ValueError(f"文件 {rel_posix} 不属于 8 类专业科学预览格式")
    low = rel_posix.lower()
    ext = Path(rel_posix).suffix.lower()
    if cat == "volume":
        from workbench import science_volumes

        kind = "nifti" if low.endswith((".nii", ".nii.gz")) else "dicom" if ext in (".dcm", ".dicom") else "mrc"
        out = science_volumes.inspect(raw, kind, opts, stats_key=raw_sha)
    elif cat == "molecule":
        out = _parse_molecule(raw.decode("utf-8", errors="replace"), ext, opts)
    elif cat in ("point-cloud", "mesh"):
        from workbench import geometry_decode
        from workbench.offline_preview import decode_offline

        try:
            try:
                out = geometry_decode.decode(raw, ext)
            except ModuleNotFoundError as missing:
                if missing.name not in ("numpy", "trimesh"):
                    raise
                out = decode_offline(raw, geometry_decode, ext, {}, "几何")
        except DataError:
            raise
        except (ValueError, OSError, KeyError, IndexError, TypeError, struct.error) as error:
            raise DataError("几何数据无效：" + (str(error)[:250] or type(error).__name__)) from error
    elif cat == "array":
        from workbench import science_arrays

        out = science_arrays.inspect(raw, ext, opts)
    elif cat == "table":
        from workbench import table_precision

        out = {"category": "table", **table_precision.inspect(raw, ext, int(opts.get("limit") or 250), opts.get("display_decimals"))}
    elif cat == "alignment":
        out = science_sequences.alignment(raw.decode("utf-8-sig"))
    elif cat == "tree":
        out = science_sequences.newick(raw.decode("utf-8-sig"))
    else:
        try:
            out = _parse_office_or_drawio(raw, ext, opts)
        except DataError:
            raise
        except (ET.ParseError, ValueError, OSError, zipfile.BadZipFile) as error:
            raise DataError(f"{ext.upper()} 文档无法读取：" + str(error)[:180]) from error
    return {"ok": True, "path": rel_posix, "sourceSha256": raw_sha, **out}


def inspect_project_member(project, lease, secret, item, options=None):
    project.check(lease)
    import local_members

    item = item if isinstance(item, dict) else {"path": str(item or "")}
    rel = item["path"]
    if not item.get("ticket"):
        _, rel = _resolve_file(project.path, rel)
    with local_members.current_scope(project, rel) as (fd, key, directory, stat):
        if directory:
            raise ValueError("请选择具体的数据文件而非目录")
        if item.get("ticket"):
            local_members.verify_reference(fd, lease, secret, item, key, directory, stat)
        member = local_members.reference(secret, lease, rel, key, False, stat)
        opts = dict(options or {})
        with os.fdopen(os.dup(fd), "rb") as stream:
            result = _inspect_open_stream(stream, stat.st_size, rel, opts, expected_sha=item.get("sha256"))
    project.check(lease)
    return dict(result, member=member)
