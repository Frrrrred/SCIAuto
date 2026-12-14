"""Versioned personal-provider credentials. Database references never name OS objects directly."""
import ctypes
import hashlib
import json
import os
import re
import sys

from . import image_credentials as vault


def slot(project, origin, model, version):
    if not isinstance(version, str) or not re.fullmatch(r"[0-9a-f]{32}", version):
        raise ValueError("图片凭据引用无效")
    scope = (project.id, project.key, project.owner, origin, model, version)
    return hashlib.sha256(json.dumps(scope,ensure_ascii=True,separators=(",", ":")).encode()).hexdigest()


def _name(key):
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ValueError("图片凭据槽无效")
    return "personal-images-" + key


def _target(key, part):
    return "SCIAuto/PersonalImages/v1/" + _name(key) + "/" + str(part)


def validate(raw):
    if not re.fullmatch(rb"[!-~]{4,4096}", raw):
        raise ValueError("图片凭据长度或格式无效")
    return raw


# The Windows generic credential blob limit is 2560 bytes.
FIRST = 2558


def write(key, raw):
    validate(raw)
    if sys.platform == "win32":
        if len(raw) > FIRST:
            vault._windows_store(_target(key, 1), raw[FIRST:])
        vault._windows_store(_target(key, 0), len(raw).to_bytes(2, "big") + raw[:FIRST])
    else:
        with vault._slot_directory(_name(key), create=True) as directory:
            vault._replace_private(directory, _name(key), raw)


def read(key):
    if sys.platform == "win32":
        first = vault._windows_read(_target(key, 0))
        if not first or len(first) < 2:
            raise ValueError("图片凭据缺失或不完整")
        size = int.from_bytes(first[:2], "big")
        if not 4 <= size <= 4096 or len(first) != 2 + min(size, FIRST):
            raise ValueError("图片凭据长度不一致")
        rest = vault._windows_read(_target(key, 1)) if size > FIRST else b""
        if rest is None or len(rest) != max(size-FIRST, 0):
            raise ValueError("图片凭据缺失或不完整")
        raw = first[2:] + rest
    else:
        with vault._slot_directory(_name(key)) as directory:
            with vault._credential_file(directory, _name(key)) as stream:
                if stream is None:
                    raise ValueError("图片凭据缺失或不完整")
                raw = stream.read(4097)
    return validate(raw)


def remove(key):
    if sys.platform == "win32":
        for part in (0, 1):
            if not vault.vault().CredDeleteW(_target(key, part), 1, 0):
                error = ctypes.get_last_error()
                if error != 1168:
                    raise ctypes.WinError(error)
    else:
        with vault._slot_directory(_name(key)) as directory:
            with vault._credential_file(directory, _name(key)) as stream:
                if stream is not None:
                    os.unlink(_name(key), dir_fd=directory)
                    os.fsync(directory)
