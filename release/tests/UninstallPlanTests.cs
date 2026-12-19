using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Security.Cryptography;

internal static class PlanTests {
    static string Digest(string file) {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(File.ReadAllBytes(file))).Replace("-","").ToLowerInvariant();
    }
    static void Assert(bool ok, string message) {
        if (!ok) throw new Exception(message);
    }
    static void Block(Action operation) {
        try { operation(); }
        catch (IOException) { return; }
        throw new Exception("expected a refused operation");
    }

    sealed class Fixture {
        internal string root, state, app, self, settings, profile, marker, data, unknown;
        internal string[] index;
        internal Fixture(string folder) {
            string path = Path.Combine(folder, "测试 " + Guid.NewGuid().ToString("N"));
            root = Directory.CreateDirectory(Path.Combine(path,"Programs","SCIAuto")).FullName;
            state = Directory.CreateDirectory(Path.Combine(path,"SCIAuto","state")).FullName;
            app = Path.Combine(root,"SCIAuto.exe");
            self = Path.Combine(root,"SCIAutoMaintenance.exe");
            settings = Path.Combine(root,"desktop.env");
            unknown = Path.Combine(root,"article.tex");
            profile = Path.Combine(state,"setup-profile.json");
            marker = Path.Combine(state,"reinstall-python.json");
            data = Path.Combine(Directory.CreateDirectory(Path.Combine(path,"项目")).FullName,"a.txt");
            File.WriteAllText(app,"installed");
            File.WriteAllText(self,"test maintenance executable");
            File.WriteAllText(settings,"# Desktop defaults\n");
            File.WriteAllText(unknown,"article");
            File.WriteAllText(data,"real");
            var json = new System.Web.Script.Serialization.JavaScriptSerializer();
            File.WriteAllText(profile, json.Serialize(new {
                mode="local-python", version="1.0.0", applicationCommit=new string('d',40),
                wheelSHA256=new string('a',64), port=57123, projectsDir=Path.GetDirectoryName(data),
                basePython=Path.Combine(path,"python.exe"),venvDir=Path.Combine(path,"venv"),
                venvPython=Path.Combine(path,"venv","Scripts","python.exe")
            }));
            index = new[]{Digest(app)+"  SCIAuto.exe", Digest(settings)+"  desktop.env"};
        }
        internal UninstallPlan Scan() { return UninstallPlan.Inspect(root,state,index,true); }
        internal void Intact() {
            Assert(File.Exists(self) && File.Exists(settings) && File.Exists(app),"installation intact");
            Assert(File.ReadAllText(data)=="real" && File.Exists(profile) && File.Exists(unknown),"user files intact");
        }
    }

    static void Main(string[] args) {
        try { Exercise(args); }
        catch (Exception ex) { Console.Error.WriteLine(ex.Message); Environment.ExitCode=1; }
    }

    static void Exercise(string[] args) {
        var original = new Fixture(args[0]);
        var p = original.Scan();
        original.Intact();
        Assert(!File.Exists(original.marker) && p.ApplicationCount == 2 && p.ApplicationBytes > 0,"preview only");
        Block(()=>p.Apply(new[]{"unexpected"},()=>{},()=>{}));
        Block(()=>p.Apply(new[]{"rebuild"},()=>{ throw new IOException("busy"); },()=>{}));
        original.Intact();
        var markerHash = Digest(original.profile);
        bool atCommit = false;
        Block(()=>p.Apply(new[]{"rebuild"},()=>{},()=>{
            atCommit = true;
            Assert(File.ReadAllText(original.marker).Contains(markerHash),"old profile binding");
            throw new IOException("registration changed");
        }));
        Assert(atCommit && !File.Exists(original.marker),"rollback after staging");
        original.Intact();
        File.AppendAllText(original.profile, " ");
        Block(()=>p.Apply(new[]{"rebuild"},()=>{},()=>{}));
        original.Intact();
        var edited = new Fixture(args[0]);
        File.WriteAllText(edited.settings,"MY CONFIG");
        File.WriteAllText(edited.app,"MY FILE");
        var plan = edited.Scan();
        Assert(plan.PreservedCount >= 2 && plan.ApplicationCount==0, "customized files protected");
        plan.Apply(new string[0],()=>{},()=>{});
        Assert(File.ReadAllText(edited.settings)=="MY CONFIG" && File.ReadAllText(edited.app)=="MY FILE","preserved");
        Assert(File.Exists(edited.unknown) && !File.Exists(edited.marker),"default never requests a rebuild");
        var race = new Fixture(args[0]);
        var before = race.Scan();
        File.WriteAllText(race.app,"replaced");
        Block(()=>before.Apply(new string[0],()=>{},()=>{}));
        race.Intact();
        var fresh = new Fixture(args[0]);
        var disposable = fresh.Scan();
        disposable.Apply(new[]{"rebuild"},()=>{},()=>{});
        Assert(File.Exists(fresh.marker) && File.Exists(fresh.profile) && File.Exists(fresh.unknown)
               && !File.Exists(fresh.app) && !File.Exists(fresh.self) && !File.Exists(fresh.settings),"selective removal");
        Assert(File.ReadAllText(fresh.data)=="real","project preserved");
        var other = new Fixture(args[0]);
        File.WriteAllText(other.marker,"existing");
        Block(()=>other.Scan().Apply(new[]{"rebuild"},()=>{},()=>{}));
        Assert(File.ReadAllText(other.marker)=="existing","cannot replace an outstanding request");
        other.Intact();
        var custom = new Fixture(args[0]);
        var customPlan=UninstallPlan.Inspect(custom.root,custom.state,custom.index,false);
        Assert(customPlan.Options.All(o=>!String.IsNullOrEmpty(o.Unavailable)),"custom state protected");
        customPlan.Apply(new string[0],()=>{},()=>{});
        Assert(!File.Exists(Path.Combine(custom.state,"local-server.lock")),"no lock left in custom state");
        var concurrent = new Fixture(args[0]);
        var planned = concurrent.Scan();
        using (var occupied = File.Open(Path.Combine(concurrent.state,"local-server.lock"),FileMode.CreateNew,FileAccess.ReadWrite,FileShare.None))
            Block(()=>planned.Apply(new string[0],()=>{},()=>{}));
        concurrent.Intact();
        var diagnostics = new Fixture(args[0]);
        string log = Path.Combine(diagnostics.state,"desktop-startup.log");
        string entry = "[2026-12-12 13:00:00.100] pid=24 desktop=abc Workbench session refreshed in place.\r\n";
        File.WriteAllText(log,entry);
        var choice=diagnostics.Scan();
        Assert(choice.Options.Single(o=>o.Id=="logs").Count==1,"startup log available");
        Block(()=>choice.Apply(new[]{"logs","logs"},()=>{},()=>{}));
        Block(()=>choice.Apply(new[]{"logs"},()=>{},()=>{throw new IOException("registry busy");}));
        diagnostics.Intact();
        Assert(File.ReadAllText(log)==entry,"restore selected diagnostics on failure");
        File.AppendAllText(log,entry);
        Block(()=>choice.Apply(new[]{"logs"},()=>{},()=>{}));
        diagnostics.Intact();
        choice=diagnostics.Scan();
        choice.Apply(new[]{"logs"},()=>{},()=>{});
        Assert(!File.Exists(log) && File.Exists(diagnostics.data) && !File.Exists(diagnostics.marker),"logs only");
        Assert(choice.ResultMessage(new[]{"logs"},choice.Leftovers).Contains("桌面启动日志"),"report choices");
        var invalid = new Fixture(args[0]);
        var json = File.ReadAllText(invalid.profile);
        File.WriteAllText(invalid.profile,json.Replace(new string('d',40),new string('0',40)));
        Block(()=>invalid.Scan().Apply(new[]{"rebuild"},()=>{},()=>{}));
        invalid.Intact();
        File.WriteAllText(invalid.profile,json.Replace("项目","SCIAuto"));
        Block(()=>invalid.Scan().Apply(new[]{"rebuild"},()=>{},()=>{}));
        invalid.Intact();
        Console.WriteLine("all maintenance assertions passed");
    }
}
