// Isolated process harness. Compiled only by test_installer_docker_update.py.
// The installer coordinator, handoff, snapshot and update event code remain real.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

// Keep the fixture headless even on interactive Windows workers.
namespace System.Windows.Forms { }
internal static class Application { internal static void EnableVisualStyles() { } }
internal enum MessageBoxButtons { OK }
internal enum MessageBoxIcon { Warning }
internal static class MessageBox {
    internal static void Show(string text,string title,MessageBoxButtons buttons,MessageBoxIcon icon) {
        Lab.Write("notice",text);
    }
}
internal static class MaintenanceCenter {
    internal static int Wait(string message,Func<int> action) { return action(); }
}

internal static class Lab {
    internal static readonly string Old=new string('a',40), Next=new string('b',40);
    internal const string Tag="local/sciauto-workbench:1.0.0";
    internal const string Pipe="fixture-only";
    internal static readonly string Root, State, App, Instance, Mode;
    internal static readonly UTF8Encoding Utf8=new UTF8Encoding(false);

    static Lab() {
        string dir=AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        Root=Path.GetFileName(dir)=="app" ? Path.GetDirectoryName(dir) : dir;
        Need(Path.GetFileName(Root).StartsWith("合成 安装 ",StringComparison.Ordinal));
        Instance=Guid.ParseExact(Read("instance"),"N").ToString("N");
        Mode=Read("mode");
        App=Path.Combine(Root,"app");
        State=Path.Combine(Root,"state");
    }

    internal static void Need(bool ok) { if (!ok) throw new IOException("Unexpected fixture call"); }
    internal static string FileAt(string name) { return Path.Combine(Root,name); }
    internal static string Read(string name) { return File.ReadAllText(FileAt(name)); }
    internal static void Write(string name,string text) { File.WriteAllText(FileAt(name),text,Utf8); }
    internal static void Log(string line) { File.AppendAllText(FileAt("trace"),line+"\n",Utf8); }
    internal static string Image(string commit) { return "sha256:"+new string(commit[0],64); }
    internal static string Commit {
        get { return (string)Desktop.ReadJson(FileAt("app/components.json"))["applicationCommit"]; }
    }
}

internal static class UserRegistration { internal static bool Registered { get { return true; } } }
internal static class InstallRepair {
    internal static bool SameRelease() { return Lab.Commit==Lab.Next; }
}
internal static class UpdateIdentity {
    internal static string Interpreter(string state) { throw new IOException("Unexpected Python mode"); }
    internal static bool IsDocker(string state) { Lab.Need(state==Lab.State); return true; }
    internal static string Check(string app,string state) {
        if (Lab.Mode.StartsWith("pair-"))
            Lab.Need(File.Exists(Path.Combine(state,"host-pair","pair.json")));
        return Registered(app,state);
    }
    internal static void CheckDockerRollback(string app,string state,string prior) {
        Lab.Need(prior==Lab.Old && Registered(app,state)==prior);
        if (Lab.Mode.StartsWith("pair-"))
            Lab.Need(!File.Exists(Path.Combine(state,"host-pair","pair.json")) &&
                     File.Exists(Path.Combine(state,"host-pair","host.pem")));
    }
    static string Registered(string app,string state) {
        Lab.Need(app==Lab.App && state==Lab.State);
        var saved=Desktop.ReadJson(Path.Combine(state,"setup-profile.json"));
        Lab.Need(Equals(saved["applicationCommit"],Lab.Commit));
        return Lab.Commit;
    }
}
internal sealed class UninstallPlan {
    internal static UninstallPlan ForMaintenance(string app,string state,bool standard) {
        Lab.Need(standard && app==Lab.App && state==Lab.State);
        return new UninstallPlan();
    }
    internal string RunWhileIdle(Action idle,Func<string> action) { throw new IOException("Unexpected Python flow"); }
    internal string RunUntilStartup(Action idle,Func<Action,string> work) {
        idle();
        using (var gate=File.Open(Lab.FileAt("service.lock"),FileMode.Create,FileAccess.ReadWrite,FileShare.None))
            return work(()=>{ gate.Dispose(); Lab.Log("release"); });
    }
}

internal sealed class DockerInventory {
    internal DockerInventory(Func<string[],string> run,string project,Dictionary<string,string> images,
                             Dictionary<string,string> volumes,int port,string pair) {
        Lab.Need(port==56543 && pair==(Lab.Mode.StartsWith("pair-") ? Path.Combine(Lab.State,"host-pair") : "")
                 && images["workbench"]==Lab.Tag);
    }
    internal string VolumeIdentity() {
        return File.Exists(Lab.FileAt("volume-changed")) ? "other-volume" : Lab.Read("volume");
    }
    internal string Inspect(bool idle) {
        Lab.Log(idle?"inspect-idle":"inspect-running");
        Lab.Need(Lab.Read("tag")==Lab.Image(Lab.Commit));
        return "fixture-container";
    }
}

internal static partial class Desktop {
    static string root, stateDir, project;
    static string LocalProject() { return "fixture-"+Lab.Instance; }
    static string FindDocker(bool required) { return "fixture"; }
    static string VerifyLocalDockerEngine(string docker) { return Lab.Pipe; }
    static Dictionary<string,string> ReadVolumeBindings(string docker,string engine) {
        return new Dictionary<string,string> {{"SCIAUTO_PROJECTS_VOLUME","restored-projects"}};
    }
    internal static Dictionary<string,object> ReadJson(string name) {
        Lab.Need(Path.GetFullPath(name).StartsWith(Lab.Root+"\\",StringComparison.OrdinalIgnoreCase));
        return new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(name));
    }

    static string RunDocker(string bin,string endpoint,Dictionary<string,string> volumes,string port,
                            bool optional,Action<string> log,params string[] args) {
        Lab.Need(bin=="fixture" && endpoint==Lab.Pipe);
        if (args[0]=="info") return "fixture-engine";
        if (args[0]=="exec" && args[3]=="fixture-container") {
            bool reserve=args.Last().Contains("hold-v1");
            File.AppendAllText(Lab.FileAt("admission"),reserve?"hold ":"probe ");
            if (reserve) return Lab.Mode=="hold-unavailable"?"unknown":"held";
            if (Lab.Mode=="post-hold-health" && Lab.Read("admission")=="probe hold probe ")
                throw new IOException("synthetic transient failure");
            // A nonzero exec exit becomes IOException in Desktop.RunDocker.
            if (Lab.Mode=="busy" || (Lab.Mode=="raced" && Lab.Read("admission").Contains("hold ")))
                throw new IOException("synthetic busy");
            return "idle";
        }
        if (args[0]=="compose") {
            int up=Array.IndexOf(args,"up");
            Lab.Need(up>2 && args[up-2]=="-f");
            var refs=(Dictionary<string,object>)ReadJson(args[up-1])["volumes"];
            var projects=(Dictionary<string,object>)refs["sciauto_projects"];
            Lab.Need(Equals(projects["external"],true) && Equals(projects["name"],"restored-projects") &&
                     !refs.ContainsKey("sciauto_packages"));
            Lab.Write("external-volumes","verified");
            return "";
        }
        Lab.Need(args[0]=="image");
        string name=args.Last();
        bool current=name==Lab.Tag;
        if (!current) Lab.Need(name.StartsWith("local/sciauto-workbench:sciauto-update-"));
        if (args[1]=="inspect") return Lab.Read(current?"tag":"pinned");
        if (args[1]=="tag") {
            Lab.Need(args[2]==Lab.Image(Lab.Old));
            Lab.Log(current?"restore":"pin");
            Lab.Write(current?"tag":"pinned",args[2]);
            return "";
        }
        Lab.Need(args[1]=="rm" && !current);
        File.Delete(Lab.FileAt("pinned"));
        Lab.Log("cleanup");
        return "";
    }

    internal static void Compose() {
        root=Lab.App;
        stateDir=Lab.State;
        project=LocalProject();
        UpdateComposeUp("fixture",Lab.Pipe,ReadVolumeBindings("fixture",Lab.Pipe),56543,
            new List<string>{"compose","-f",Path.Combine(stateDir,"compose.active.json"),"up","-d"});
    }
}

internal static partial class Setup {
    static string InstallDirectory { get { return Lab.App; } }
    static string DesktopStateDirectory { get { return Lab.State; } }
    static string GetCurrentDesktopName() { return "fixture"; }
    static bool MsiInstalled() { return false; }
    static bool CanResume() { return true; }
    static string Quote(string value) { throw new IOException("Unexpected Python"); }
    static void CheckDesktopIdle(string desktop) { Lab.Need(desktop=="fixture"); }
    static int Locked(Func<int> run) { return run(); }

    // Emulate the existing staged file transaction, including rollback when the
    // real afterRegistration callback rejects the candidate.
    static int Deploy(string[] args,bool extract,bool quiet,string desktop,Action<string> report,
                      string folder,string source,object plan,bool links,string prior,Action accept=null) {
        Lab.Need(accept!=null && prior==Lab.Old && !extract && quiet && args.SequenceEqual(new[]{"--quiet"}));
        string stage=Lab.FileAt("stage");
        Lab.Log("stage");
        CheckStagedUpgrade(stage);
        var files=new[]{"SCIAuto.exe","components.json"};
        var saved=files.ToDictionary(n=>n,n=>File.ReadAllBytes(Path.Combine(Lab.App,n)));
        try {
            foreach (string name in files) File.Copy(Path.Combine(stage,name),Path.Combine(Lab.App,name),true);
            Lab.Log("deploy");
            accept();
            Lab.Log("commit");
            return 0;
        } catch {
            foreach (string name in files) File.WriteAllBytes(Path.Combine(Lab.App,name),saved[name]);
            Lab.Log("unwind");
            throw;
        }
    }

    static int Handoff() {
        using (var handoff=new UpdateHandoff()) {
            handoff.Prepare(Lab.FileAt("fixture.exe"),DesktopRevision.Tag,"v1.0.0-r1",Lab.Old);
            Lab.Need(handoff.Ready);
            Lab.Log("handoff");
            handoff.Commit();
        }
        return 0;
    }

    static int Child(string[] args) {
        Lab.Need(Desktop.AdmitDesktop() && Desktop.UpdateChild!=null &&
                 Environment.GetEnvironmentVariable("DOCKER_HOST")==Lab.Pipe);
        string commit=Lab.Commit;
        byte[] image=File.ReadAllBytes(typeof(Setup).Assembly.Location);
        Lab.Need(Encoding.ASCII.GetString(image,image.Length-40,40)==commit);
        bool old=commit==Lab.Old;
        string who=old?"old-":"new-";
        string command=args.Length==0?"window":args.Single().Substring(2);
        Lab.Log(who+command);
        if (command=="stop") {
            Lab.Need(Lab.Read("admission")==(Lab.Mode=="post-hold-health"?"probe hold probe probe ":"probe hold probe "));
            if (old && Lab.Mode=="drift") {
                Lab.Write("state/compose.active.json","concurrent");
                return 1;
            }
            return !old && Lab.Mode=="stop-fails"?1:0;
        }
        if (command=="check") {
            using (File.Open(Lab.FileAt("service.lock"),FileMode.Open,FileAccess.ReadWrite,FileShare.None)) {}
            if (Lab.Mode.StartsWith("pair-")) {
                string file=Lab.FileAt("state/host-pair/pair.json");
                if (!old) { File.Delete(file); return 1; }
                Lab.Need(!File.Exists(file));
                if (Lab.Mode=="pair-rebuild") File.WriteAllText(file,"regenerated");
            }
            if (!old) {
                Lab.Write("tag",Lab.Image(commit));
                foreach (string file in new[]{"setup-profile.json","compose.active.json"})
                    Lab.Write("state/"+file,Lab.Read("state/"+file).Replace(Lab.Old,commit));
                if (Lab.Mode=="volume-drift") Lab.Write("volume-changed","1");
            }
            Desktop.Compose();
            return !old && new[]{"health","rollback-fails","stop-fails"}.Contains(Lab.Mode)?1:0;
        }
        Lab.Need(command=="window");
        if ((!old && Lab.Mode=="window") || (old && Lab.Mode=="rollback-fails")) return 0;
        using (var done=EventWaitHandle.OpenExisting(Desktop.UpdateEvent))
        using (var ready=EventWaitHandle.OpenExisting(Desktop.Signal(Desktop.UpdateChild))) {
            Lab.Log("window-ready");
            ready.Set();
            Lab.Need(done.WaitOne(15000));
            Lab.Write("window-accepted",commit);
        }
        return 0;
    }

    static int Main(string[] args) {
        try {
            Lab.Write("pid-"+Process.GetCurrentProcess().Id,"");
            if (args.Length==1 && args[0]=="--fixture-handoff") return Handoff();
            if (args.Length>0 && args[0]==UpdateHandoff.Flag) {
                int code=AcceptDesktopUpdate(args);
                Lab.Write("done.tmp",code.ToString());
                File.Move(Lab.FileAt("done.tmp"),Lab.FileAt("done"));
                return code;
            }
            return Child(args);
        } catch (Exception ex) {
            Lab.Log("failed "+ex.GetType().Name+" "+ex.Message);
            return 4;
        }
    }
}
