"""Array preview in the active science runtime or the existing pinned offline image."""
from . import array_decode
from .offline_preview import decode_offline
from .plot_data import DataError


def inspect(raw, extension, options):
    if not isinstance(options, dict) or len(raw) > array_decode.LIMIT:
        raise DataError("数组选项无效或文件超过 256 MiB")
    try:
        try:
            return array_decode.decode(raw, extension, options)
        except ModuleNotFoundError as missing:
            if missing.name not in {"numpy", "h5py", "scipy"}:
                raise
            return decode_offline(raw, array_decode, extension, {k:options[k] for k in ("dataset","index") if k in options}, "数组")
    except DataError:
        raise
    except Exception as error:
        raise DataError(f"{extension.upper()} 数组解码失败：{str(error)[:300] or type(error).__name__}") from error
