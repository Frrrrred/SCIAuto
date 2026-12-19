using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

internal static class UserRegistrationTests {
    static void Check(bool ok, string name) {
        if (!ok) throw new Exception("User registration: " + name);
    }

    static void Fails(Action action) {
        try { action(); }
        catch (IOException) { return; }
        throw new Exception("Expected a registration conflict or failure");
    }

    static void CheckOwner() {
        var values = UserRegistration.Values();
        Func<string, object> read = key => values.ContainsKey(key) ? values[key] : null;
        Check(UserRegistration.Owned(read), "new uninstall entry");
        Check(!UserRegistration.MatchesPending(read,"test"),"ordinary installs cannot be adopted");
        values["PendingMigration"]="test";
        Check(UserRegistration.MatchesPending(read,"test"),"recover interrupted registration");
        Check(!UserRegistration.MatchesPending(read,"other"),"recovery must match this package");
        values["InstallLocation"]="another application";
        Check(!UserRegistration.MatchesPending(read,"test"),"preserve foreign registration");
        values=UserRegistration.Values();
        Check((string)values["UninstallString"] == "\"" + Path.Combine(Setup.InstallDirectory,
            "SCIAutoMaintenance.exe") + "\" --uninstall", "uninstall arguments");
        foreach (var key in new[] {"InstallLocation", "UninstallString", "SCIAutoOwner"}) {
            var original = values[key];
            values[key] = original + " --extra";
            Check(!UserRegistration.Owned(read), "reject changed " + key);
            values.Remove(key);
            Check(!UserRegistration.Owned(read), "reject missing " + key);
            values[key] = original;
        }
    }

    internal static void Run() {
        CheckOwner();
        var root = Path.Combine(Path.GetTempPath(), "SCIAuto shell " + Guid.NewGuid().ToString("N"));
        var desktop = Path.Combine(root, "Desktop");
        var menu = Path.Combine(root, "Programs", "SCIAuto");
        var link = Path.Combine(desktop, "SCIAuto.lnk");
        Directory.CreateDirectory(desktop);
        try {
            var links = new UserRegistration.LinkSet(menu, desktop, Setup.InstallDirectory);
            Check(!links.Match(), "empty shell");
            Action fail = () => { throw new IOException("synthetic registration failure"); };
            Fails(() => links.Apply(fail));
            Check(!Directory.Exists(menu) && !File.Exists(link), "rollback on registry failure");
            int calls = 0;
            links.Apply(() => calls++);
            links.Apply(() => calls++);
            Check(calls == 2 && links.Match(), "idempotent registration");
            Fails(() => links.Remove(fail));
            Check(links.Match(), "rollback shortcut removal on registry failure");
            File.Delete(link);
            Check(!links.Match(), "detect missing shortcut");
            Check(links.SafeToMigrate(), "missing shortcut can be recreated");
            links.Apply(() => {});
            Check(links.Match(), "repair missing shortcut");
            var configure = Path.Combine(menu, "配置 SCIAuto 环境.lnk");
            Check(File.Exists(configure) && Directory.GetFiles(menu).Length == 4, "menu layout");
            Check(File.Exists(Path.Combine(menu,"SCIAuto 迁移与空间.lnk")), "independent maintenance link");
            File.Copy(configure, link, true);
            Check(!links.Match(), "wrong shortcut arguments");
            Check(!links.SafeToMigrate(), "never remove a repurposed shortcut");
            Fails(() => links.Apply(() => calls++));
            Check(calls == 2, "collision detected before writing registry");
            var retained = File.ReadAllBytes(link);
            links.Remove(() => calls++);
            Check(calls == 3 && !Directory.Exists(menu), "remove owned shortcuts");
            Check(File.ReadAllBytes(link).SequenceEqual(retained), "preserve unrelated shortcut");
        } finally {
            Directory.Delete(root, true);
        }
    }
}
