"""Decode geometry from a single, authorized byte stream. Positions keep source units."""
import io
import json
import math
import struct
import sys

LIMIT = 256 * 1024 * 1024
MAX_RECORDS = 4_000_000


def sample_ids(total, maximum):
    n = min(total, maximum)
    return [i * (total - 1) // max(1, n - 1) for i in range(n)]


def cloud(vertices, colors=None):
    import numpy as np
    points = np.asarray(vertices, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3 or len(points)==0:
        raise ValueError("点云缺少有效 XYZ 坐标")
    valid=np.flatnonzero(np.isfinite(points).all(axis=1))
    if not len(valid):
        raise ValueError("点云中没有有限的 XYZ 坐标")
    ids = valid[sample_ids(len(valid),800)].tolist()
    samples = points[ids].tolist()
    if colors is not None:
        rgb = np.asarray(colors)[:, :3]
        if rgb.shape != points.shape or not np.isfinite(rgb).all() or np.any(rgb<0) or np.any(rgb>255):
            raise ValueError("点云颜色通道无效")
        for row, color in zip(samples, rgb[ids].tolist()):
            row.extend(color)
    return {"category":"point-cloud","vertexCount":len(points),"invalidPointCount":len(points)-len(valid),"pointIds":ids,"points":samples,
            "bounds":[points[valid].min(axis=0).tolist(),points[valid].max(axis=0).tolist()]}


def mesh(vertices, faces):
    import numpy as np
    points = np.asarray(vertices, dtype=np.float64)
    faces = np.asarray(faces)
    if points.ndim!=2 or points.shape[1]!=3 or not np.isfinite(points).all():
        raise ValueError("网格顶点无效")
    if faces.ndim!=2 or faces.shape[1]!=3 or not len(faces) or faces.dtype.kind not in "iu":
        raise ValueError("缺少可绘制的三角面")
    if faces.min()<0 or faces.max()>=len(points):
        raise ValueError("面引用了不存在的顶点")
    parts = []
    for start in range(0,len(faces),16384):
        tri = points[faces[start:start+16384]]
        normals = np.cross(tri[:,1]-tri[:,0], tri[:,2]-tri[:,0])
        areas = np.hypot(np.hypot(normals[:,0],normals[:,1]),normals[:,2])*0.5
        parts.append(math.fsum(areas))
    area = math.fsum(parts)
    if not math.isfinite(area):
        raise ValueError("面积超出可表示的范围")
    ids = sample_ids(len(faces),400)
    return {"category":"mesh","vertexCount":len(points),"triangleCount":len(faces),"triangleIds":ids,
            "surfaceArea":area,"triangles":points[faces[ids]].tolist(),
            "bounds":[points.min(axis=0).tolist(),points.max(axis=0).tolist()]}


def triangulate(points, face):
    """Ear clipping on the dominant projection of a simple planar polygon."""
    import numpy as np
    if len(face)<3 or min(face)<0 or max(face)>=len(points) or len(set(face))!=len(face):
        raise ValueError("多边形顶点索引无效")
    if len(face)==3:
        return [tuple(face)]
    if len(face)>1024:
        raise ValueError("单个多边形超过预览上限")
    pts=np.asarray([points[i] for i in face],dtype=np.float64)
    pts=pts-pts[0]
    normal=np.cross(pts,np.roll(pts,-1,axis=0)).sum(axis=0)
    norm=math.hypot(*normal)
    if not norm or max(abs(pts@(normal/norm)))>max(1e-12,float(np.ptp(pts,axis=0).max())*1e-8):
        raise ValueError("非平面或退化多边形无确定预览面积")
    uv=np.delete(pts,np.argmax(np.abs(normal)),axis=1)
    def cross(a,b,c):
        u,v=uv[b]-uv[a];x,y=uv[c]-uv[a]
        return u*y-v*x
    orientation=1 if sum(cross(0,i,i+1) for i in range(1,len(face)-1))>0 else -1
    ring=list(range(len(face)))
    triangles=[]
    while len(ring)>3:
        for pos,b in enumerate(ring):
            a,c=ring[pos-1],ring[(pos+1)%len(ring)]
            if orientation*cross(a,b,c)<=0:
                continue
            if any(min(orientation*cross(a,b,i),orientation*cross(b,c,i),orientation*cross(c,a,i))>=0
                   for i in ring if i not in (a,b,c)):
                continue
            triangles.append((face[a],face[b],face[c]))
            del ring[pos]
            break
        else:
            raise ValueError("多边形拓扑无效，无法三角化")
    return triangles+[tuple(face[i] for i in ring)]


def legacy_vtk(raw):
    import numpy as np
    stream=io.BytesIO(raw)
    if not stream.readline().lower().startswith(b"# vtk datafile version "):
        raise ValueError("缺少 legacy VTK 文件头")
    stream.readline()
    encoding=stream.readline().strip().upper()
    kind=stream.readline().strip().upper()
    if encoding not in (b"ASCII",b"BINARY") or kind not in (b"DATASET POLYDATA",b"DATASET UNSTRUCTURED_GRID"):
        raise ValueError("支持 legacy VTK POLYDATA 与 UNSTRUCTURED_GRID")
    def values(n,dt):
        if not 0<=n<=MAX_RECORDS*5:
            raise ValueError("VTK 数据记录超过上限")
        if encoding==b"BINARY":
            dtype=np.dtype(dt)
            block=stream.read(n*dtype.itemsize)
            if len(block)!=n*dtype.itemsize or stream.readline().strip():
                raise ValueError("VTK 二进制数据块不完整")
            return np.frombuffer(block,dtype=dtype)
        tokens=[]
        while len(tokens)<n:
            line=stream.readline()
            if not line:
                raise ValueError("VTK 数据块截断")
            tokens.extend(line.split())
        if len(tokens)!=n:
            raise ValueError("VTK 记录数与正文不匹配")
        return np.asarray(tokens,dtype=dt)

    points=None
    surfaces=[]
    cells=types=None
    for line in stream:
        fields=line.split()
        if not fields:continue
        op=fields[0].upper()
        if op in (b"POINT_DATA",b"CELL_DATA"):break
        if op==b"POINTS" and len(fields)==3 and points is None:
            dtype={b"float":">f4",b"double":">f8"}.get(fields[2].lower())
            if dtype is None:raise ValueError("不支持的 VTK 顶点类型")
            points=values(int(fields[1])*3,dtype).reshape(-1,3)
        elif op in (b"POLYGONS",b"TRIANGLE_STRIPS",b"CELLS",b"LINES",b"VERTICES") and len(fields)==3:
            count=int(fields[1])
            if count<0 or count>MAX_RECORDS:raise ValueError("VTK 单元数量无效")
            if raw[stream.tell():stream.tell()+8].upper().startswith(b"OFFSETS"):
                def connectivity(keyword, n):
                    label=stream.readline().strip().lower().split()
                    dtypes={b"vtktypeint64":">i8",b"vtktypeint32":">i4"}
                    if len(label)!=2 or label[0]!=keyword or label[1] not in dtypes:
                        raise ValueError("VTK 连接表类型无效")
                    return values(n,dtypes[label[1]]).tolist()
                offsets=connectivity(b"offsets",count)
                data=connectivity(b"connectivity",int(fields[2]))
                if not offsets or offsets[0]!=0 or offsets[-1]!=len(data) or any(y<=x for x,y in zip(offsets,offsets[1:])):
                    raise ValueError("VTK 单元偏移量无效")
                records=[data[x:y] for x,y in zip(offsets,offsets[1:])]
            else:
                data=values(int(fields[2]),">i4").tolist()
                pos=0
                records=[]
                for _ in range(count):
                    if pos>=len(data) or data[pos]<1 or pos+1+data[pos]>len(data):
                        raise ValueError("VTK 单元连接表截断")
                    end=pos+1+data[pos];records.append(data[pos+1:end]);pos=end
                if pos!=len(data):raise ValueError("VTK 单元数量与连接表不符")
            if op==b"CELLS":cells=records
            elif op==b"POLYGONS":surfaces.extend(records)
            elif op==b"TRIANGLE_STRIPS":
                for r in records:
                    surfaces.extend([r[i+(i%2)],r[i+1-(i%2)],r[i+2]] for i in range(len(r)-2)
                                    if len(set(r[i:i+3]))==3)
        elif op==b"CELL_TYPES" and len(fields)==2:
            types=values(int(fields[1]),">i4")
        else:raise ValueError("不支持的 legacy VTK 几何段："+op.decode("ascii","replace")[:36])
    if points is None:raise ValueError("VTK 缺少顶点")
    if kind.endswith(b"UNSTRUCTURED_GRID"):
        if cells is None or types is None or len(cells)!=len(types):raise ValueError("VTK 单元与类型未对齐")
        boundary={}
        for face,code in zip(cells,types):
            if code in (5,7,9):
                if code in (5,9) and len(face)!={5:3,9:4}[code]:raise ValueError("VTK 面顶点数错误")
                surfaces.append(face)
            elif code==10 and len(face)==4:
                a,b,c,d=face
                for side in ((a,c,b),(a,b,d),(b,c,d),(c,a,d)):
                    key=tuple(sorted(side))
                    if key in boundary:boundary[key]=None
                    else:boundary[key]=side
            elif code not in (1,2,3,4):raise ValueError("不支持的 VTK 单元类型 "+str(code))
        surfaces.extend(f for f in boundary.values() if f is not None)
    return mesh(points,[t for face in surfaces for t in triangulate(points,face)])


def obj(raw):
    vertices=[];triangles=[]
    for line in raw.decode("utf-8-sig").splitlines():
        fields=line.partition("#")[0].split()
        if not fields:continue
        if fields[0]=="v":
            if len(fields)<4:raise ValueError("OBJ 顶点缺少坐标")
            vertices.append(tuple(map(float,fields[1:4])))
        elif fields[0]=="f":
            face=[]
            for part in fields[1:]:
                i=int(part.split("/")[0])
                face.append(i-1 if i>0 else len(vertices)+i if i<0 else -1)
            triangles.extend(triangulate(vertices,face))
    return mesh(vertices,triangles)


def ply(raw):
    from trimesh.exchange.ply import load_ply
    source=io.BytesIO(raw)
    result=load_ply(source,fix_texture=False,skip_materials=True,prefer_color="vertex")
    vertices=result["vertices"]
    elements=result["metadata"]["_ply_raw"]
    if len(vertices)!=elements["vertex"]["length"]:raise ValueError("PLY 顶点数与正文不匹配")
    if elements.get("face",{}).get("length",0):
        return mesh(vertices,result["faces"])
    return cloud(vertices,result.get("vertex_colors"))


def stl(raw):
    from trimesh.exchange.stl import load_stl
    if len(raw)>=84 and len(raw)!=84+50*struct.unpack_from("<I",raw,80)[0] and not raw.lstrip().lower().startswith(b"solid"):
        raise ValueError("STL 二进制长度与面数不符")
    result=load_stl(io.BytesIO(raw))
    return mesh(result["vertices"],result["faces"])


def pcd(raw):
    import numpy as np
    s=io.BytesIO(raw);meta={}
    for line in s:
        parts=line.strip().split()
        if not parts or parts[0].startswith(b"#"):continue
        key=parts[0].decode("ascii").upper()
        meta[key]=[x.decode("ascii") for x in parts[1:]]
        if key=="DATA":break
    names=meta["FIELDS"]
    sizes,types=meta["SIZE"],meta["TYPE"]
    counts=list(map(int,meta.get("COUNT",["1"]*len(names))))
    if len({len(names),len(sizes),len(types),len(counts)})!=1 or any(i<1 for i in counts):
        raise ValueError("PCD 字段无效")
    dtype=[]
    for n,size,t,num in zip(names,sizes,types,counts):
        dt="<"+{"F":"f","I":"i","U":"u"}[t]+size
        dtype.append((n,dt) if num==1 else (n,dt,(num,)))
    count=int(meta["POINTS"][0])
    if not 0<count<=MAX_RECORDS:raise ValueError("PCD 点数无效")
    mode=meta["DATA"][0]
    if mode=="binary":
        records=np.frombuffer(s.read(),dtype=dtype)
    elif mode=="ascii" and all(n==1 for n in counts):
        records=np.loadtxt(s,dtype=dtype,ndmin=1)
    else:raise ValueError("支持 ASCII 或未压缩二进制 PCD")
    if len(records)!=count:raise ValueError("PCD 点数与正文不符")
    xyz=np.column_stack([records[k] for k in ("x","y","z")])
    color=None
    for k in ("rgb","rgba"):
        if k in names:
            packed=records[k].view("<u4")
            color=np.column_stack([(packed>>shift)&255 for shift in (16,8,0)])
            break
    return cloud(xyz,color)


def decode(raw,ext):
    if len(raw)>LIMIT:raise ValueError("几何文件超过 256 MiB")
    reader={".vtk":legacy_vtk,".obj":obj,".stl":stl,".ply":ply,".pcd":pcd}[ext]
    return {"format":ext[1:],**reader(raw)}


if __name__=="__main__":
    try:
        print(json.dumps(decode(sys.stdin.buffer.read(LIMIT+1),sys.argv[1]),allow_nan=False))
    except Exception as error:
        sys.exit(str(error)[:300] or type(error).__name__)
