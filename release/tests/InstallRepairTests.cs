using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Collections.Generic;
using System.Security.Cryptography;

// Synthetic seams only. Never compile Bootstrap, registry I/O, or an actual installer into this probe.
internal static class Setup {
    internal static string InstallDirectory;
    internal static bool MatchesInstalledBinary(Stream data, string expected) {
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(data)).Replace("-","").ToLowerInvariant() == expected;
    }
}

internal static class UserRegistration {
    internal static bool Registered = true;
    internal static string[] Rows;
    internal static string[] PreviousFiles() { return Rows; }
}

internal static class UserInstall {
    internal static bool Installer = true;
    internal static string MaintenanceDigest() {
        if (!Installer) throw new InvalidDataException("Maintenance resource not present");
        return PortablePayload.Hash("maintenance");
    }
    internal static void WriteMaintenance(string stage) {
        File.WriteAllText(Path.Combine(stage,"SCIAutoMaintenance.exe"), "maintenance");
    }
}

internal static class PortablePayload {
    internal static string LastStage;
    internal static string[] Extra = new string[0];
    internal static string Hash(string text) {
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(text))).Replace("-","").ToLowerInvariant();
    }
    internal static readonly string[] Names = {
        "SCIAuto.exe","nested/path.py","changed.txt","desktop.env","shared","stream"
    };
    internal static string[] Index(string name) {
        if (name!="SCIAuto.installed.sha256") throw new Exception("unexpected index");
        return Names.Select(s => Hash(s)+"  "+s).Concat(Extra).ToArray();
    }
    internal static string Extract(string msi, string stage, Action<string> report, bool portable) {
        if (portable) throw new Exception("portable requested");
        LastStage = stage;
        foreach (var name in Names) {
            string path = Path.Combine(stage,name);
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllText(path,msi=="bad" && name=="nested/path.py" ? "corrupt" : name);
        }
        return Path.Combine(stage,"SCIAuto.exe");
    }
}

internal static class InstallRepairTests {
    static void Check(bool condition,string message) {
        if (!condition) throw new Exception(message);
    }
    static void Rejected(Action apply) {
        try { apply(); }
        catch (IOException) { return; }
        catch (InvalidDataException) { return; }
        throw new Exception("expected refusal");
    }
    static int Main(string[] args) {
        try { Run(args); return 0; }
        catch (Exception e) {
            Console.Error.WriteLine(e.GetType().Name + " / " + e.Message);
            return 1;
        }
    }
    static void Run(string[] args) {
        if (args.Length==2) {
            Setup.InstallDirectory=args[0];
            UserRegistration.Rows=PortablePayload.Index("SCIAuto.installed.sha256");
            var guarded = InstallRepair.Inspect();
            Check(guarded.Preserved.Contains("nested/path.py"),"linked parent selected");
            Check(guarded.EnvironmentMissing && !guarded.Preserved.Contains("desktop.env") &&
                  guarded.Summary.Contains("desktop.env"),"missing configuration misreported");
            guarded.Apply("ok",delegate{},delegate{});
            Check(!File.Exists(Path.Combine(args[1],"path.py")),"escaped through link");
            Check(!File.Exists(Path.Combine(args[0],"desktop.env")),"configuration recreated");
            Console.WriteLine("link assertions passed");
            return;
        }
        Setup.InstallDirectory = args[0];
        string app = Path.Combine(args[0],"SCIAuto.exe");
        string nested = Path.Combine(args[0],"nested","path.py");
        string maintenance = Path.Combine(args[0],"SCIAutoMaintenance.exe");
        UserRegistration.Rows = new string[0];
        Check(!InstallRepair.SameRelease(),"empty registration");
        Rejected(()=>InstallRepair.Inspect());
        UserRegistration.Rows = PortablePayload.Index("SCIAuto.installed.sha256");
        UserRegistration.Registered = false;
        Check(!InstallRepair.SameRelease(),"unowned install");
        UserRegistration.Registered = true;
        UserInstall.Installer=false;
        Check(!InstallRepair.SameRelease(),"independent maintenance binary");
        UserInstall.Installer=true;
        foreach (string name in new[]{"../escape","C:/outside","foo:bar","sciauto.EXE","nested\\path.py","bad. "}) {
            PortablePayload.Extra=new[]{PortablePayload.Hash(name)+"  "+name};
            UserRegistration.Rows=PortablePayload.Index("SCIAuto.installed.sha256");
            Check(!InstallRepair.SameRelease(),"bad embedded or registered path");
        }
        PortablePayload.Extra=new string[0];
        UserRegistration.Rows=PortablePayload.Index("SCIAuto.installed.sha256");
        Check(InstallRepair.SameRelease(),"same release");
        var plan = InstallRepair.Inspect();
        Check(!plan.EnvironmentMissing && plan.Preserved.Contains("desktop.env"),"config not preserved");
        Check(plan.CanRepair && plan.Missing.Length==3 && plan.Changed.SequenceEqual(new[]{"changed.txt"}),"classification");
        Check(plan.Preserved.Length==3 && !File.Exists(app),"retained");
        using(var held=File.OpenRead(Path.Combine(args[0],"changed.txt")))
            Check(InstallRepair.Inspect().Preserved.Contains("changed.txt"),"open file");
        Check(!plan.Missing.Contains("desktop.env") && !plan.Missing.Contains("unknown.txt"),"unmanaged file");
        Rejected(()=>plan.Apply("bad",message=>{
            Check(!File.Exists(app) && !File.Exists(nested),"unverified staging reached install root");
        },delegate{}));
        Check(!File.Exists(app) && !File.Exists(maintenance),"bad stage");
        File.WriteAllText(app,"new");
        Rejected(()=>plan.Apply("ok",delegate{},delegate{}));
        Check(File.ReadAllText(app)=="new" && !File.Exists(nested),"intervening edit");
        File.Delete(app);
        var original = UserRegistration.Rows;
        UserRegistration.Rows = original.Reverse().ToArray();
        Check(!InstallRepair.SameRelease(),"index order changed");
        Rejected(()=>plan.Apply("ok",delegate{},delegate{}));
        UserRegistration.Rows = original;
        bool published = false;
        Rejected(()=>plan.Apply("ok",delegate{},()=>{
            if (!File.Exists(app)) return;
            published = true;
            Check(File.Exists(nested),"partial publish");
            File.WriteAllText(Path.Combine(PortablePayload.LastStage,"outside-index"),"untouched");
            throw new IOException("simulated last check failure");
        }));
        Check(published && !File.Exists(app) && !File.Exists(maintenance) && !File.Exists(nested),"rollback");
        Check(!Directory.Exists(Path.GetDirectoryName(nested)),"empty directory left over");
        Check(File.ReadAllText(Path.Combine(PortablePayload.LastStage,"outside-index"))=="untouched","foreign file");
        Check(!String.IsNullOrEmpty(plan.CleanupNotice),"missing cleanup notice");
        Rejected(()=>plan.Apply("ok",delegate{},()=>{
            if (!File.Exists(app)) return;
            Rejected(()=>File.WriteAllText(app,"intervening writer"));
            UserRegistration.Rows = new string[0];
        }));
        UserRegistration.Rows = original;
        Check(!File.Exists(app) && !File.Exists(nested),"registration rollback");
        plan.Apply("ok",delegate{},delegate{});
        Check(!Directory.Exists(PortablePayload.LastStage),"temporary payload");
        Check(String.IsNullOrEmpty(plan.CleanupNotice),"stale cleanup notice");
        Check(File.ReadAllText(app)=="SCIAuto.exe" && File.ReadAllText(nested)=="nested/path.py"
            && File.ReadAllText(maintenance)=="maintenance","verified repair");
        var done = InstallRepair.Inspect();
        Check(done.Verified==3 && !done.CanRepair && done.Missing.Length==0,"idempotent");
        Console.WriteLine("repair assertions passed");
    }
}
