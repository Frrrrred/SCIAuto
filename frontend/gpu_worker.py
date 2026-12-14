"""Single-card Slurm batch worker for a migrated SCIAuto integer-count project."""
import csv
import ctypes as c
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile

# PTX 6.0 avoids a build-toolkit dependency on the selected compute node.
# One thread handles this bounded validation input. Three signed 64-bit outputs
# contain the sum, minimum and maximum. No host reduction produces these values.
KERNEL = b"""
.version 6.0
.target sm_50
.address_size 64
.visible .entry counts(.param .u64 input_ptr, .param .u32 count, .param .u64 output_ptr) {
 .reg .pred %done;
 .reg .u32 %n;
 .reg .s32 %x, %small, %large;
 .reg .u64 %src, %dst;
 .reg .s64 %sum, %wide;
 ld.param.u64 %src, [input_ptr];
 ld.param.u32 %n, [count];
 ld.param.u64 %dst, [output_ptr];
 mov.s64 %sum, 0;
 mov.s32 %small, 2147483647;
 mov.s32 %large, -2147483648;
 loop:
   ld.global.s32 %x, [%src];
   cvt.s64.s32 %wide, %x;
   add.s64 %sum, %sum, %wide;
   min.s32 %small, %small, %x;
   max.s32 %large, %large, %x;
   add.u64 %src, %src, 4;
   sub.u32 %n, %n, 1;
   setp.eq.u32 %done, %n, 0;
   @!%done bra loop;
 st.global.s64 [%dst], %sum;
 cvt.s64.s32 %wide, %small;
 st.global.s64 [%dst+8], %wide;
 cvt.s64.s32 %wide, %large;
 st.global.s64 [%dst+16], %wide;
 ret;
}
"""


class Cuda:
    def __init__(self):
        self.library=c.CDLL("libcuda.so.1")

    def call(self, name, *args):
        result=getattr(self.library,name)(*args)
        if result:raise RuntimeError("%s returned CUDA error %d"%(name,result))

    def device(self):
        self.call("cuInit",0)
        count=c.c_int()
        self.call("cuDeviceGetCount",c.byref(count))
        if count.value<1:raise ValueError("expected an allocated CUDA device")
        device=c.c_int()
        self.call("cuDeviceGet",c.byref(device),0)
        name=c.create_string_buffer(256)
        bus=c.create_string_buffer(32)
        driver=c.c_int()
        self.call("cuDeviceGetName",name,len(name),device)
        self.call("cuDeviceGetPCIBusId",bus,len(bus),device)
        self.call("cuDriverGetVersion",c.byref(driver))
        return device,{"backend":"CUDA Driver","device":name.value.decode(),"pciBusId":bus.value.decode(),
                       "driverVersion":driver.value,"visibleDeviceCount":count.value,"kernelSha256":hashlib.sha256(KERNEL).hexdigest()}

    def function(self,cleanup,device):
        context=c.c_void_p()
        self.call("cuCtxCreate_v2",c.byref(context),0,device)
        cleanup.callback(self.call,"cuCtxDestroy_v2",context)
        module=c.c_void_p()
        self.call("cuModuleLoadData",c.byref(module),c.c_char_p(KERNEL))
        cleanup.callback(self.call,"cuModuleUnload",module)
        function=c.c_void_p()
        self.call("cuModuleGetFunction",c.byref(function),module,b"counts")
        return function

    def allocate(self,cleanup,size):
        pointer=c.c_uint64()
        self.call("cuMemAlloc_v2",c.byref(pointer),c.c_size_t(size))
        cleanup.callback(self.call,"cuMemFree_v2",pointer)
        return pointer

    def reduce(self,values):
        device,info=self.device()
        src=(c.c_int32*len(values))(*values)
        dst=(c.c_int64*3)()
        with ExitStack() as cleanup:
            function=self.function(cleanup,device)
            inp=self.allocate(cleanup,c.sizeof(src))
            out=self.allocate(cleanup,c.sizeof(dst))
            self.call("cuMemcpyHtoD_v2",inp,src,c.c_size_t(c.sizeof(src)))
            length=c.c_uint32(len(values))
            params=(c.c_void_p*3)(c.addressof(inp),c.addressof(length),c.addressof(out))
            self.call("cuLaunchKernel",function,1,1,1,1,1,1,0,None,params,None)
            self.call("cuCtxSynchronize")
            self.call("cuMemcpyDtoH_v2",dst,out,c.c_size_t(c.sizeof(dst)))
        return tuple(dst),info


def allocation(node):
    from slurm_policy import compute_node
    compute_node(node)
    host=compute_node(socket.gethostname().split(".")[0])
    job=os.environ.get("SLURM_JOB_ID","")
    allocated=os.environ.get("SLURMD_NODENAME") or os.environ.get("SLURM_JOB_NODELIST")
    if not job.isdecimal() or allocated!=node or host!=node:
        raise ValueError("GPU execution requires the selected Slurm compute node")
    return host,job


def inputs(root):
    raw=(root/"files/counts.csv").read_bytes()
    proof=json.loads((root/"receipt.json").read_bytes())
    sha=hashlib.sha256(raw).hexdigest()
    if sha!=proof["files"]["counts.csv"]:raise ValueError("migrated input changed")
    reader=csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if not reader.fieldnames or reader.fieldnames.count("count")!=1:raise ValueError("expected count column")
    values=[int(r["count"]) for r in reader]
    if not 1<=len(values)<=65536:raise ValueError("expected 1 to 65536 rows")
    if min(values)<-2147483648 or max(values)>2147483647:raise ValueError("expected signed 32-bit counts")
    return values,proof["source"],sha


def publish(root,result):
    with tempfile.NamedTemporaryFile(dir=str(root),delete=False) as f:
        temp=Path(f.name)
    try:
        temp.write_text(json.dumps(result,sort_keys=True,separators=(",",":"))+"\n",encoding="utf8")
        os.link(str(temp),str(root/"gpu-result.json"))
    finally:temp.unlink()


def run(root,node):
    host,job=allocation(node)
    values,source,checksum=inputs(root)
    (total,minimum,maximum),execution=Cuda().reduce(values)
    if (total,minimum,maximum)!=(sum(values),min(values),max(values)):raise ValueError("GPU reduction differs from input")
    execution.update(slurmJobId=job,node=node)
    result={"task":"gpu-integer-count-summary-v1","source":source,"inputSha256":checksum,"host":host,"execution":execution,
            "statistics":{"rows":len(values),"total":total,"mean":total/len(values),"minimum":minimum,"maximum":maximum}}
    publish(root,result)


if __name__=="__main__":run(Path(sys.argv[1]),sys.argv[2])
