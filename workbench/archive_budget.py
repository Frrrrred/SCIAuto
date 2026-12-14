"""Shared central-directory and expanded-byte limits for untrusted ZIP inputs."""
import struct
import zipfile


class ArchiveBudget:
    def __init__(self, *, members=16384, expanded=512*1024*1024, depth=12,
                 directory=8*1024*1024, manifest=8*1024*1024, container=512*1024*1024):
        self.members = members
        self.remaining = expanded
        self.depth = depth
        self.directory = directory
        self.manifest = manifest
        self.container = container

    def inspect(self, stream, level=0):
        size = stream.seek(0, 2)
        if size > self.container:
            raise ValueError("归档输入字节超限")
        end = zipfile._EndRecData(stream)
        stream.seek(0)
        if end is None:
            return False
        count, length, start = end[4:7]
        if level >= self.depth or count > self.members or length > self.directory:
            raise ValueError("归档层数、条目或目录超限")
        stop = start + length
        if (end[1] or end[2] or end[3] != count or end[0] != zipfile.stringEndArchive
                or stop != end[zipfile._ECD_LOCATION] or stop > size):
            raise ValueError("归档目录无效")
        stream.seek(start)
        for _ in range(count):
            hdr = stream.read(46)
            if len(hdr) != 46 or hdr[:4] != zipfile.stringCentralDir:
                raise ValueError("归档目录条目无效")
            stream.seek(sum(struct.unpack_from("<HHH", hdr, 28)), 1)
            if stream.tell() > stop:
                raise ValueError("归档目录无效")
        if stream.tell() != stop:
            raise ValueError("归档条目数不符")
        self.members -= count
        self.directory -= length
        stream.seek(0)
        return True

    def preflight(self, infos):
        if sum(info.file_size for info in infos) > self.remaining:
            raise ValueError("归档展开字节超限")

    def chunks(self, stream, limit=None):
        available = self.remaining if limit is None else min(limit,self.remaining)
        while True:
            chunk = stream.read(min(1024*1024, available+1))
            if not chunk:
                return
            if len(chunk) > available:
                raise ValueError("归档展开字节超限")
            self.remaining -= len(chunk)
            available -= len(chunk)
            yield chunk
