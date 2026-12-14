"""Composer aspect ratios, bounded provider outputs, and pre-ratio database reads."""
SIZES = {"auto": None, "1:1": (1024, 1024), "16:9": (1536, 864), "9:16": (864, 1536)}
LEGACY = "1:1"


class UnsupportedRatio(ValueError):
    pass


class UnexpectedDimensions(ValueError):
    pass


def wire_size(ratio):
    if not isinstance(ratio, str) or ratio not in SIZES:
        raise UnsupportedRatio("不支持此比例。可选 Auto、1:1、16:9 或 9:16。")
    dims = SIZES[ratio]
    return "auto" if dims is None else f"{dims[0]}x{dims[1]}"


def check_pixels(dims, ratio):
    if ratio == "auto":
        width, height = dims
        if max(dims) > 4096 or width * height > 8 * 1024 * 1024:
            raise UnexpectedDimensions("Auto 回执超过本机允许的解码尺寸")
    elif dims != SIZES[ratio]:
        raise UnexpectedDimensions(f"请求尺寸 {wire_size(ratio)}，收到 {dims[0]}x{dims[1]}，未保存该批图像")


def has_column(db):
    return any(row[1] == "aspect_ratio" for row in db.execute("PRAGMA table_info(image_jobs)"))


def ensure_column(db):
    if not has_column(db):
        db.execute("ALTER TABLE image_jobs ADD COLUMN aspect_ratio TEXT NOT NULL DEFAULT '1:1'")


def select_column(db):
    return "aspect_ratio AS aspectRatio" if has_column(db) else "'1:1' AS aspectRatio"
