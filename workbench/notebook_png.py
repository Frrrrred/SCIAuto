"""Bound static PNG representations before storing or previewing Notebook output."""
import base64
import binascii
import hashlib
import struct
import zlib

PNG_MIME="image/png"
PNG_LIMIT=16*1024*1024
SIGNATURE=b"\x89PNG\r\n\x1a\n"


def valid_chunks(raw):
    pos=8
    has_data=False
    while pos+12<=len(raw):
        size=int.from_bytes(raw[pos:pos+4],"big")
        tag=raw[pos+4:pos+8]
        end=pos+8+size
        if end+4>len(raw) or zlib.crc32(raw[pos+4:end])!=int.from_bytes(raw[end:end+4],"big"):
            return False
        has_data |= tag==b"IDAT"
        pos=end+4
        if tag==b"IEND":
            return size==0 and pos==len(raw) and has_data
    return False


def valid_header(raw,limit):
    if not 33<=len(raw)<=limit or not raw.startswith(SIGNATURE+b"\x00\x00\x00\rIHDR"):
        return False
    width,height=struct.unpack(">II",raw[16:24])
    return 0<width<=8192 and 0<height<=8192 and width*height<=4194304


def decode_png(encoded,limit=PNG_LIMIT):
    if not isinstance(encoded,str) or len(encoded)>4*((limit+2)//3):
        return None
    try:
        raw=base64.b64decode(encoded,validate=True)
    except (ValueError,binascii.Error):
        return None
    return raw if valid_header(raw,limit) and valid_chunks(raw) else None


def listed_result(result):
    # History retains the execution text and immutable PNG fingerprints. The active cell carries the pixels.
    for out in result.get("outputs",[]):
        data=out.get("data",{})
        if PNG_MIME in data:
            raw=decode_png(data.pop(PNG_MIME))
            if raw is not None:
                out["pngSHA256"]=hashlib.sha256(raw).hexdigest()
    return result
