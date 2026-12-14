"""Read one authorized scalar volume. This module can run in the pinned scientific image."""
import gzip
import io
import json
import math
import sys
import struct

LIMIT = 256 * 1024 * 1024
# Account for simultaneously live input, decoder workspace and scalar output.
PEAK_LIMIT = 2 * LIMIT


def check_rle_frame(frame, rows, cols, width):
    if len(frame) < 64:
        raise ValueError("Incomplete DICOM RLE header")
    segments, *offsets = struct.unpack_from("<16I", frame)
    if segments != width or offsets[0] != 64:
        raise ValueError("DICOM RLE segments disagree with pixel width")
    ends = offsets[1:segments] + [len(frame)]
    for start, end in zip(offsets, ends):
        if not start < end <= len(frame):
            raise ValueError("Invalid DICOM RLE segment")
        count = 0
        while start < end and count < rows * cols:
            code = frame[start]
            start += 1
            if code < 128:
                start += code + 1
                count += code + 1
            elif code > 128:
                start += 1
                count += 257 - code
        if count != rows * cols or start > end or end - start > 1:
            raise ValueError("DICOM RLE length disagrees with declared frame")


def check_compressed_frames(ds, rows, cols, frames, bits):
    from pydicom import uid
    from pydicom.encaps import generate_frames
    from pydicom.pixels.utils import _get_jpg_parameters
    syntax = ds.file_meta.TransferSyntaxUID
    count = 0
    for frame in generate_frames(ds.PixelData, number_of_frames=frames):
        count += 1
        if count > frames:
            raise ValueError("Unexpected extra DICOM frames")
        if syntax == uid.RLELossless:
            check_rle_frame(frame, rows, cols, bits // 8)
            continue
        if syntax in uid.JPEGTransferSyntaxes or syntax in uid.JPEGLSTransferSyntaxes:
            params = _get_jpg_parameters(frame)
            height, width = params.get("height"), params.get("width")
            samples, precision = params.get("components"), params.get("precision", 0)
        elif syntax in uid.JPEG2000TransferSyntaxes and frame.startswith(b"\xff\x4f\xff\x51") and len(frame) >= 45:
            right, bottom, x, y, tile_w, tile_h = struct.unpack_from(">6I", frame, 8)
            width, height = right - x, bottom - y
            samples = struct.unpack_from(">H", frame, 40)[0]
            precision = 1 + (frame[42] & 127)
            if not tile_w or not tile_h or tile_w * tile_h > LIMIT // 4:
                raise ValueError("Invalid JPEG 2000 tile dimensions")
        else:
            raise ValueError("DICOM compression has no bounded frame reader")
        if (height, width, samples) != (rows, cols, 1) or not 0 < precision <= bits:
            raise ValueError("Encoded DICOM frame disagrees with declared dimensions or width")
    if count != frames:
        raise ValueError("DICOM frame count mismatch")


def dicom(raw):
    import numpy as np
    import pydicom
    from pydicom.filereader import _read_file_meta_info, read_dataset, read_preamble
    from pydicom.uid import DeflatedExplicitVRLittleEndian, ExplicitVRLittleEndian
    if len(raw) > LIMIT or 2 * len(raw) > PEAK_LIMIT:
        raise ValueError("DICOM input exceeds preview memory budget")
    source = io.BytesIO(raw)
    read_preamble(source, force=False)
    metadata = _read_file_meta_info(source)
    resident = 2 * len(raw)
    if metadata.get("TransferSyntaxUID") == DeflatedExplicitVRLittleEndian:
        import zlib
        inflater = zlib.decompressobj(-zlib.MAX_WBITS)
        cap = min(LIMIT, (PEAK_LIMIT - resident) // 3)
        unpacked = inflater.decompress(memoryview(raw)[source.tell():], cap + 1)
        if len(unpacked) > cap or not inflater.eof:
            raise ValueError("Deflated DICOM exceeds preview memory budget or is incomplete")
        resident += 2 * len(unpacked)
        ds = read_dataset(io.BytesIO(unpacked), False, True)
        metadata.TransferSyntaxUID = ExplicitVRLittleEndian
        ds.file_meta = metadata
        del unpacked
    else:
        source.seek(0)
        ds = pydicom.dcmread(source)
    if ds.get("PhotometricInterpretation") not in ("MONOCHROME1", "MONOCHROME2"):
        raise ValueError("Only monochrome DICOM images are supported")
    if "PerFrameFunctionalGroupsSequence" in ds:
        raise ValueError("DICOM per-frame geometry requires a series-aware decoder")
    rows, cols = int(ds.Rows), int(ds.Columns)
    frames = int(ds.get("NumberOfFrames", 1))
    bits = int(ds.BitsAllocated)
    if min(rows, cols, frames) <= 0 or int(ds.SamplesPerPixel) != 1 or bits not in (1, 8, 16, 32, 64):
        raise ValueError("Invalid scalar DICOM dimensions or pixel width")
    count = rows * cols * frames
    width = max(1, bits // 8)
    encoded = next((len(ds[key].value) for key in ("PixelData", "FloatPixelData", "DoubleFloatPixelData") if key in ds), 0)
    syntax = ds.file_meta.get("TransferSyntaxUID")
    if not syntax:
        raise ValueError("DICOM transfer syntax is missing")
    # Encapsulation buffers and codec working planes can be wider than the stored samples.
    frame_workspace = 3 * encoded + rows * cols * max(16, 4 * width) if syntax.is_compressed else 0
    if (not encoded or count * width > LIMIT or
            resident + frame_workspace + 2 * count * width > PEAK_LIMIT):
        raise ValueError("DICOM pixel data exceeds preview memory budget")
    if syntax.is_compressed:
        check_compressed_frames(ds, rows, cols, frames, bits)
    else:
        required = (count * bits + 7) // 8
        if encoded not in (required, required + (required % 2)):
            raise ValueError("DICOM native pixel length disagrees with metadata")
    ds.pixel_array_options(allow_excess_frames=False)
    pixels = ds.pixel_array
    if pixels.size != count or pixels.dtype.itemsize != width:
        raise ValueError("DICOM pixel data disagrees with declared dimensions or width")
    if pixels.ndim == 2:
        pixels = pixels[None,:,:]
    if pixels.ndim != 3:
        raise ValueError("Expected frames, rows and columns in DICOM pixel data")
    voxels = pixels.transpose(2,1,0)
    slope,offset=float(ds.get("RescaleSlope",1)),float(ds.get("RescaleIntercept",0))
    if not all(math.isfinite(value) for value in (slope, offset)):
        raise ValueError("Invalid DICOM intensity calibration")
    spacing = ds.get("PixelSpacing")
    zstep = ds.get("SpacingBetweenSlices")
    thickness = ds.get("SliceThickness")
    steps = [float(spacing[1]),float(spacing[0]),abs(float(zstep)) if zstep is not None else None] if spacing is not None else [None,None,None]
    affine=None
    if spacing is not None and "ImagePositionPatient" in ds and "ImageOrientationPatient" in ds:
        direction=np.asarray(ds.ImageOrientationPatient,dtype=float).reshape(2,3)
        origin=np.asarray(ds.ImagePositionPatient,dtype=float)
        if voxels.shape[2]==1 or zstep is not None:
            affine=np.eye(4)
            affine[:3,0]=direction[0]*steps[0]
            affine[:3,1]=direction[1]*steps[1]
            affine[:3,2]=np.cross(*direction)*(float(zstep) if zstep is not None else 0.)
            affine[:3,3]=origin
            affine[:2,:]*=-1
    return voxels,dict(format="dicom",scale=[slope,offset],spacing=steps,unit="mm",worldSpace="RAS",affine=affine,
                       thickness=float(thickness) if thickness is not None else None,
                       inverted=ds.PhotometricInterpretation=="MONOCHROME1",validPreamble=True)


_NIFTI_DTYPES = {
    2: "u1",
    4: "i2",
    8: "i4",
    16: "f4",
    64: "f8",
    256: "i1",
    512: "u2",
    768: "u4",
    1024: "i8",
    1280: "u8",
    1536: "f16",
}
_NIFTI_UNITS = {0: "unknown", 1: "meter", 2: "mm", 3: "micron"}


def _nifti_header_fallback(mm):
    import math
    import struct
    import numpy as np

    hdr = bytes(mm[:544])
    if len(hdr) < 348:
        raise ValueError("Incomplete NIfTI header")
    le_sz = int.from_bytes(hdr[:4], "little")
    be_sz = int.from_bytes(hdr[:4], "big")
    if 348 in (le_sz, be_sz):
        order = "<" if le_sz == 348 else ">"
        dims = struct.unpack_from(order + "8h", hdr, 40)
        dt_code = struct.unpack_from(order + "h", hdr, 70)[0]
        pixdim = struct.unpack_from(order + "8f", hdr, 76)
        vox_off, scl_slope, scl_inter = struct.unpack_from(order + "3f", hdr, 108)
        xyzt = hdr[123]
        qform_code, sform_code = struct.unpack_from(order + "2h", hdr, 252)
        srows = struct.unpack_from(order + "12f", hdr, 280) if sform_code > 0 else None
        qvals = struct.unpack_from(order + "6f", hdr, 256) if qform_code > 0 else None
        min_off = 352
    elif 540 in (le_sz, be_sz) and len(hdr) >= 540:
        order = "<" if le_sz == 540 else ">"
        dt_code = struct.unpack_from(order + "h", hdr, 12)[0]
        dims = struct.unpack_from(order + "8q", hdr, 16)
        pixdim = struct.unpack_from(order + "8d", hdr, 104)
        vox_off = float(struct.unpack_from(order + "q", hdr, 168)[0])
        scl_slope, scl_inter = struct.unpack_from(order + "2d", hdr, 176)
        qform_code, sform_code = struct.unpack_from(order + "2i", hdr, 344)
        srows = struct.unpack_from(order + "12d", hdr, 400) if sform_code > 0 else None
        qvals = struct.unpack_from(order + "6d", hdr, 352) if qform_code > 0 else None
        xyzt = struct.unpack_from(order + "i", hdr, 500)[0]
        min_off = 544
    else:
        raise ValueError("Unsupported NIfTI header")
    if dt_code not in _NIFTI_DTYPES:
        raise ValueError("Only scalar real-valued NIfTI volumes are supported")
    try:
        dtype = np.dtype(order + _NIFTI_DTYPES[dt_code])
    except TypeError as error:
        raise ValueError("NIfTI scalar type is unavailable on this platform") from error
    if dt_code == 1536 and np.finfo(dtype).nmant != 112:
        raise ValueError("IEEE binary128 NIfTI is unavailable on this platform")
    ndim = int(dims[0])
    shape = tuple(int(d) for d in dims[1 : 1 + ndim])
    bitpix = struct.unpack_from(order + "h", hdr, 72 if min_off == 352 else 14)[0]
    magic = hdr[344:348] if min_off == 352 else hdr[4:12]
    if (ndim not in (3, 4) or min(shape) <= 0 or bitpix != dtype.itemsize * 8
            or magic not in (b"n+1\0", b"n+2\0\r\n\x1a\n")
            or not math.isfinite(vox_off) or vox_off < min_off or int(vox_off) != vox_off):
        raise ValueError("Invalid NIfTI dimensions, pixel width, signature or offset")
    offset = int(vox_off)
    zooms = [abs(float(v)) for v in pixdim[1:4]]
    affine = None
    if srows is not None:
        aff = np.eye(4, dtype=np.float64)
        aff[0, :] = srows[0:4]
        aff[1, :] = srows[4:8]
        aff[2, :] = srows[8:12]
        affine = aff.tolist()
        steps = np.linalg.norm(aff[:3, :3], axis=0).tolist()
    elif qvals is not None:
        qb, qc, qd, qx, qy, qz = (float(v) for v in qvals)
        qa = math.sqrt(max(0.0, 1.0 - (qb * qb + qc * qc + qd * qd)))
        qfac = -1.0 if pixdim[0] < 0 else 1.0
        rot = np.array(
            [
                [qa * qa + qb * qb - qc * qc - qd * qd, 2 * (qb * qc - qa * qd), 2 * (qb * qd + qa * qc)],
                [2 * (qb * qc + qa * qd), qa * qa + qc * qc - qb * qb - qd * qd, 2 * (qc * qd - qa * qb)],
                [2 * (qb * qd - qa * qc), 2 * (qc * qd + qa * qb), qa * qa + qd * qd - qb * qb - qc * qc],
            ],
            dtype=np.float64,
        )
        aff = np.eye(4, dtype=np.float64)
        aff[:3, :3] = rot * np.array([zooms[0], zooms[1], zooms[2] * qfac], dtype=np.float64)
        aff[:3, 3] = [qx, qy, qz]
        affine = aff.tolist()
        steps = np.linalg.norm(aff[:3, :3], axis=0).tolist()
    else:
        steps = zooms
    if scl_slope == 0.0 or math.isnan(scl_slope):
        scale = [1, 0]
    else:
        scale = [float(scl_slope), 0.0 if math.isnan(scl_inter) else float(scl_inter)]
    unit = _NIFTI_UNITS.get(int(xyzt) & 0x07, "unknown")
    return dict(
        dtype=dtype.str,
        shape=shape,
        offset=offset,
        scale=scale,
        format="nifti",
        spacing=steps,
        unit=unit,
        worldSpace="RAS",
        affine=affine,
        streamed=True,
    )


def nifti_header(mm, *, payload_length=None):
    import numpy as np
    if len(mm) < 348 or bytes(mm[:2]) == b"\x1f\x8b":
        raise ValueError("Compressed or incomplete NIfTI cannot be memory-mapped directly")
    fallback = _nifti_header_fallback(mm)
    if payload_length is not None:
        end = fallback["offset"] + math.prod(fallback["shape"]) * np.dtype(fallback["dtype"]).itemsize
        if end > payload_length:
            raise ValueError("NIfTI payload incomplete")
    try:
        import nibabel as nib
    except ModuleNotFoundError:
        return fallback
    hdr_head = bytes(mm[:8])
    header_sizes = [int.from_bytes(hdr_head[:4], order) for order in ("little", "big")]
    cls = nib.Nifti1Image if 348 in header_sizes else (nib.Nifti2Image if 540 in header_sizes else None)
    if cls is None:
        raise ValueError("Unsupported NIfTI header")
    hdr_len = 348 if cls is nib.Nifti1Image else 540
    hdr = cls.header_class(bytes(mm[:hdr_len]))
    dtype = hdr.get_data_dtype()
    if dtype.kind not in "biuf":
        raise ValueError("Only scalar real-valued NIfTI volumes are supported")
    shape = tuple(int(d) for d in hdr.get_data_shape())
    offset = int(hdr.get_data_offset())
    known = bool(hdr["sform_code"] or hdr["qform_code"])
    affine = hdr.get_best_affine().tolist() if known else None
    steps = nib.affines.voxel_sizes(np.asarray(affine)).tolist() if known else [float(v) for v in hdr.get_zooms()[:3]]
    slope,inter=hdr.get_slope_inter()
    return dict(dtype=dtype.str,shape=shape,offset=offset,scale=[slope,inter] if slope is not None else [1,0],format="nifti", spacing=steps, unit=hdr.get_xyzt_units()[0], worldSpace="RAS", affine=affine, streamed=True)


def nifti(raw):
    import numpy as np
    if len(raw) > LIMIT:
        raise ValueError("NIfTI input exceeds preview limit")
    compressed_bytes = 0
    if raw.startswith(b"\x1f\x8b"):
        compressed_bytes = len(raw)
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            raw = stream.read(min(LIMIT, (PEAK_LIMIT - compressed_bytes) // 2) + 1)
    if len(raw) > LIMIT or compressed_bytes + 2 * len(raw) > PEAK_LIMIT:
        raise ValueError("NIfTI exceeds preview memory budget")
    meta = nifti_header(raw, payload_length=len(raw))
    dtype = np.dtype(meta.pop("dtype"))
    shape = tuple(meta.pop("shape"))
    offset = meta.pop("offset")
    total = math.prod(shape) * dtype.itemsize
    if total > LIMIT or offset + total > len(raw) or compressed_bytes + len(raw) + total > PEAK_LIMIT:
        raise ValueError("NIfTI payload incomplete or exceeds preview memory budget")
    # Store only the scalar payload; calibration is applied to displayed samples and statistics.
    array = np.ndarray(shape, dtype=dtype, buffer=raw, offset=offset, order="F").copy(order="K")
    meta.pop("streamed", None)
    if meta["affine"] is not None:
        meta["affine"] = np.asarray(meta["affine"], dtype=np.float64)
    return array, meta


def mrc(raw):
    import math
    import struct
    import numpy as np
    if len(raw)<1024:
        raise ValueError("Incomplete MRC header")
    formats={0:"i1",1:"i2",2:"f4",6:"u2",12:"f2"}
    order=">" if raw[212:214]==b"\x11\x11" else "<"
    nc,nr,ns,mode=struct.unpack_from(order+"4i",raw)
    mapping=struct.unpack_from(order+"3i",raw,64)
    if mode not in formats or min(nc,nr,ns)<1 or sorted(mapping)!=[1,2,3]:
        raise ValueError("Unsupported MRC dimensions, axis mapping or voxel mode")
    dtype=np.dtype(order+formats[mode])
    extra=struct.unpack_from(order+"i",raw,92)[0]
    size=nc*nr*ns*dtype.itemsize
    if extra<0 or size>LIMIT or 1024+extra+size>len(raw):
        raise ValueError("MRC voxel payload incomplete or exceeds the size limit")
    stored=np.frombuffer(raw,dtype,count=nc*nr*ns,offset=1024+extra).reshape(ns,nr,nc)
    axes=(mapping[2],mapping[1],mapping[0])
    data=stored.transpose(tuple(axes.index(i) for i in (1,2,3)))
    counts=struct.unpack_from(order+"3i",raw,28)
    lengths=struct.unpack_from(order+"3f",raw,40)
    steps=[length/count if count>0 and length>0 else None for length,count in zip(lengths,counts)]
    angles=struct.unpack_from(order+"3f",raw,52)
    origin=np.asarray(struct.unpack_from(order+"3f",raw,196))
    affine=None
    if all(v is not None for v in steps) and all(0<a<180 for a in angles):
        alpha,beta,gamma=map(math.radians,angles)
        x,y,z=steps
        cy=(math.cos(alpha)-math.cos(beta)*math.cos(gamma))/math.sin(gamma)
        cz2=1-math.cos(beta)**2-cy**2
        if cz2<=0:
            raise ValueError("Invalid MRC cell angles")
        basis=np.array([[x,y*math.cos(gamma),z*math.cos(beta)],[0,y*math.sin(gamma),z*cy],[0,0,z*math.sqrt(cz2)]])
        if not origin.any():
            starts=struct.unpack_from(order+"3i",raw,16)
            origin=basis@np.array([starts[mapping.index(i)] for i in (1,2,3)])
        affine=np.eye(4);affine[:3,:3]=basis;affine[:3,3]=origin
    return data,dict(format="mrc",unit="Å",spacing=steps,voxelSpacingAngstrom=steps,worldSpace="XYZ",affine=affine)


def decode(raw,kind):
    import numpy as np
    array,meta={"dicom":dicom,"nifti":nifti,"mrc":mrc}[kind](raw)
    if array.ndim not in (3,4) or min(array.shape)<1 or array.nbytes>LIMIT:
        raise ValueError("Only 3D or 4D scalar volumes up to 256 MiB are supported")
    if meta["affine"] is not None:
        if not np.isfinite(meta["affine"]).all():
            raise ValueError("Invalid world transform")
        meta["affine"]=meta["affine"].tolist()
    if any(s is not None and (not np.isfinite(s) or s<=0) for s in meta["spacing"]):
        raise ValueError("Invalid voxel spacing")
    return array,meta


if __name__=="__main__":
    import numpy as np
    try:
        if sys.argv[1]=="nifti-header":
            print(json.dumps(nifti_header(sys.stdin.buffer.read(544)),allow_nan=False))
            sys.exit(0)
        array,meta=decode(sys.stdin.buffer.read(LIMIT+1),sys.argv[1])
        sys.stdout.buffer.write(json.dumps(meta,allow_nan=False).encode("ascii")+b"\n")
        payload=io.BytesIO()
        np.save(payload,array,allow_pickle=False)
        sys.stdout.buffer.write(payload.getbuffer())
    except Exception as error:
        print(str(error)[:300],file=sys.stderr)
        sys.exit(2)
