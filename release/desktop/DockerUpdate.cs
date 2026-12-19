using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

// Both processes perform the checks against the same fixed local Docker endpoint.
// Only the installer holds the rollback references across the binary replacement.
internal static partial class Desktop {
    internal static string UpdateEvent {
        get { return @"Local\SCIAuto.DockerUpdate."+LocalProject(); }
    }

    internal static bool DockerUpdateInProgress() {
        EventWaitHandle active;
        if (!EventWaitHandle.TryOpenExisting(UpdateEvent,out active)) return false;
        using (active) return !active.WaitOne(0);
    }

    internal const string ChildVariable="SCIAUTO_DESKTOP_UPDATE_CHILD";
    const string MountVariable="SCIAUTO_DESKTOP_UPDATE_MOUNTS";
    const string StopVariable="SCIAUTO_DESKTOP_UPDATE_HOLD";
    static string stopStarted;
    static string previousMounts;
    internal static string Signal(string id) { return UpdateEvent+"."+id; }
    internal static string UpdateChild;

    internal static bool AdmitDesktop() {
        string id=Environment.GetEnvironmentVariable(ChildVariable);
        stopStarted=Environment.GetEnvironmentVariable(StopVariable);
        if (stopStarted!=null) Environment.SetEnvironmentVariable(StopVariable,null);
        previousMounts=Environment.GetEnvironmentVariable(MountVariable);
        if (previousMounts!=null) Environment.SetEnvironmentVariable(MountVariable,null);
        if (!String.IsNullOrEmpty(id)) Environment.SetEnvironmentVariable(ChildVariable,null);
        if (!DockerUpdateInProgress()) return String.IsNullOrEmpty(id);
        EventWaitHandle authorized;
        Guid ignored;
        if (!Guid.TryParseExact(id,"N",out ignored) ||
            !EventWaitHandle.TryOpenExisting(Signal(id),out authorized)) return false;
        authorized.Dispose();
        UpdateChild=id;
        return true;
    }

    internal static void CheckStopWindow() {
        if (UpdateChild==null || stopStarted==null) return;
        long stamp;
        if (!long.TryParse(stopStarted,out stamp)) throw new IOException("无法确认维护时限。");
        long elapsed=System.Diagnostics.Stopwatch.GetTimestamp()-stamp;
        // The server resumes admission after 45s. Leave time for Compose to stop web.
        if (elapsed<0 || elapsed>=25L*System.Diagnostics.Stopwatch.Frequency)
            throw new IOException("本次维护时限已过，未停止服务。请稍后重试。");
    }

    // Compose must not silently initialize an empty named volume if a previously
    // verified mount disappears while a new image is building.
    static void UpdateComposeUp(string bin,string endpoint,Dictionary<string,string> bindings,
                                int port,List<string> up) {
        if (UpdateChild==null) {
            RunDocker(bin,endpoint,bindings,port.ToString(),false,null,up.ToArray());
            return;
        }
        var live=new DockerUpdate(root,stateDir);
        if (previousMounts!=live.mounts || endpoint!=live.engine)
            throw new IOException("原有数据卷或本机 Docker 引擎已变化，未启动服务。");
        var data=ReadJson(Path.Combine(stateDir,"compose.active.json"));
        var sources=(Dictionary<string,object>)data["volumes"];
        var references=new Dictionary<string,object>();
        foreach (var key in sources.Keys) {
            if (key=="sciauto_packages" && !live.images.ContainsKey("science")) continue;
            string name;
            if (!bindings.TryGetValue(key.ToUpperInvariant()+"_VOLUME",out name))
                name=project+"_"+key;
            references.Add(key,new { external=true, name=name });
        }
        string file=Path.Combine(stateDir,"update-"+Guid.NewGuid().ToString("N")+".json");
        using (var stream=new FileStream(file,FileMode.CreateNew,FileAccess.Write,FileShare.None))
        using (var writer=new StreamWriter(stream,new UTF8Encoding(false)))
            writer.Write(new JavaScriptSerializer().Serialize(new { volumes=references }));
        try {
            up.InsertRange(up.IndexOf("up"),new[]{"-f",file});
            RunDocker(bin,endpoint,bindings,port.ToString(),false,null,up.ToArray());
        } finally { File.Delete(file); }
    }

    internal static string CheckDockerPackage(string stage,string current) {
        var old=ReadJson(Path.Combine(current,"components.json"));
        var next=ReadJson(Path.Combine(stage,"components.json"));
        if (!Equals(old["version"],next["version"]) ||
            !Equals(old["dockerDataCompatibility"],1) || !Equals(next["dockerDataCompatibility"],1) ||
            Equals(old["applicationCommit"],next["applicationCommit"]) ||
            !Equals(next["schemaVersion"],2) || !Equals(next["platform"],"linux/amd64") ||
            !((System.Collections.IEnumerable)next["supportedModes"]).Cast<object>().Contains("local-docker") ||
            new DriveInfo(Path.GetPathRoot(stage)).AvailableFreeSpace<512L*1024*1024)
            throw new IOException("Docker 数据版本、安装包或可用空间不满足自动升级条件。");
        return (string)next["applicationCommit"];
    }

    internal sealed class DockerUpdate {
        readonly string docker, engineId;
        internal readonly string engine;
        internal readonly string mounts;
        internal readonly Dictionary<string,string> images;
        readonly DockerInventory inventory;
        readonly Dictionary<string,object> profile;
        string holdStarted;
        readonly string[] keys={"mode","version","port","projectsDir","mirror","hostPairDir","hostPython","localDistDir","composeFile"};

        internal DockerUpdate(string app,string state) {
            root=app;
            stateDir=state;
            project=LocalProject();
            docker=FindDocker(true);
            engine=VerifyLocalDockerEngine(docker);
            engineId=Run("info","--format","{{.ID}}");
            if (String.IsNullOrWhiteSpace(engineId)) throw new IOException("无法核对 Docker 引擎。");
            profile=ReadJson(Path.Combine(state,"setup-profile.json"));
            images=((Dictionary<string,object>)profile["imageTags"]).ToDictionary(x=>x.Key,x=>(string)x.Value);
            inventory=new DockerInventory(Run,project,images,ReadVolumeBindings(docker,engine),
                (int)profile["port"],(string)profile["hostPairDir"]);
            using (var sha=SHA256.Create())
                mounts=Convert.ToBase64String(sha.ComputeHash(Encoding.UTF8.GetBytes(engineId+"|"+inventory.VolumeIdentity())));
        }

        string Run(params string[] args) {
            return RunDocker(docker,engine,null,null,false,null,args);
        }

        internal void SetEndpoint(System.Diagnostics.ProcessStartInfo child) {
            child.EnvironmentVariables.Remove(StopVariable);
            if (holdStarted!=null && child.Arguments=="--stop") {
                child.EnvironmentVariables[StopVariable]=holdStarted;
                holdStarted=null;
            }
            child.EnvironmentVariables.Remove("DOCKER_CONTEXT");
            child.EnvironmentVariables["DOCKER_HOST"]=engine;
            child.EnvironmentVariables[MountVariable]=mounts;
        }

        internal DockerUpdateSnapshot Snapshot() {
            return new DockerUpdateSnapshot(Run,images,inventory,stateDir);
        }

        internal void CheckEngine() {
            if (engineId!=Run("info","--format","{{.ID}}"))
                throw new IOException("Docker 引擎已更改。");
        }

        internal void Inspect(bool idle,bool hold=false) {
            CheckEngine();
            var live=ReadJson(Path.Combine(stateDir,"setup-profile.json"));
            if (keys.Any(key=>!Equals(live[key],profile[key])) ||
                !((System.Collections.IEnumerable)profile["roles"]).Cast<object>().SequenceEqual(
                    ((System.Collections.IEnumerable)live["roles"]).Cast<object>()))
                throw new IOException("更新期间运行环境已更改。");
            string id=inventory.Inspect(idle);
            if (!idle) return;
            using (var source=typeof(Desktop).Assembly.GetManifestResourceStream("SCIAuto.DockerActivity.py"))
            using (var data=new MemoryStream()) {
                source.CopyTo(data);
                string script="import base64;exec(base64.b64decode('"+Convert.ToBase64String(data.ToArray())+"'))";
                Func<string> probe=()=>{
                    try { return Run("exec","--user","sciauto",id,"python3","-IB","-c",script); }
                    catch (IOException) {
                        // A health check may overlap either sample. Require the
                        // same service, clean processes and a new complete probe.
                        Thread.Sleep(400);
                        if (inventory.Inspect(true)!=id) throw;
                        return Run("exec","--user","sciauto",id,"python3","-IB","-c",script);
                    }
                };
                if (probe()!="idle") throw new IOException("未确认工作台空闲。");
                if (hold) {
                    // A private, bounded admission hold closes the gap between
                    // the disk/process snapshot and Compose stopping the old web service.
                    const string reserve=@"import os,socket as s,struct
c=s.socket(s.AF_UNIX,s.SOCK_SEQPACKET)
c.settimeout(8)
c.connect(b'\0sciauto.update.v1')
p,u,_=struct.unpack('3i',c.getsockopt(s.SOL_SOCKET,s.SO_PEERCRED,12))
if p!=1 or u!=os.geteuid(): raise SystemExit(1)
c.sendall(b'hold-v1')
if c.recv(16)!=b'held-v1': raise SystemExit(1)
print('held')";
                    holdStarted=System.Diagnostics.Stopwatch.GetTimestamp().ToString();
                    if (Run("exec","--user","sciauto",id,"python3","-IB","-c",reserve)!="held" ||
                        probe()!="idle") throw new IOException("未能暂停接收新任务。");
                }
            }
        }
    }
}
