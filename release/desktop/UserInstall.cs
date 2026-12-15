using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Windows.Forms;

// This installer owns only its per-user registration and indexed application files.
// A legacy MSI must release its files inside a rollback-capable transaction first.
internal static class UserInstall {
    const string Maintenance = "SCIAutoMaintenance.exe";
    static string Root { get { return Setup.InstallDirectory; } }

    static void RejectLink(string path) {
        try {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("安装目录中有链接。请检查目录后重试。");
        } catch (FileNotFoundException) { }
        catch (DirectoryNotFoundException) { }
    }

    internal static string SafePath(string root, string name) {
        RejectLink(root);
        string path = root;
        foreach (string part in name.Split('\\','/')) {
            if (part.Length == 0 || part == "." || part == ".." || part.TrimEnd(' ','.') != part ||
                part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
                throw new InvalidDataException("工作台文件名无效。");
            path = Path.Combine(path, part);
            RejectLink(path);
        }
        return path;
    }

    internal static bool Healthy() {
        if (!UserRegistration.Registered) return false;
        string file = SafePath(Root, Maintenance);
        if (!File.Exists(file)) return false;
        using (var input = File.OpenRead(file))
            return Setup.MatchesInstalledBinary(input, MaintenanceDigest());
    }

    internal static string MaintenanceDigest() {
        return PortablePayload.Index("SCIAuto.maintenance.sha256").Single();
    }

    static void WriteMaintenance(string stage) {
        using (var src = typeof(UserInstall).Assembly.GetManifestResourceStream("SCIAuto.maintenance"))
        using (var dest = new FileStream(Path.Combine(stage,Maintenance), FileMode.CreateNew, FileAccess.ReadWrite)) {
            src.CopyTo(dest);
            dest.Position = 0;
            if (!Setup.MatchesInstalledBinary(dest, MaintenanceDigest()))
                throw new InvalidDataException("卸载程序校验失败。");
        }
    }

    static void CleanEmpty(string folder) {
        try { Directory.Delete(folder, false); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    static void ReplaceOne(string stage, string root, string name, Stack<Action> undo, bool replace) {
        string from = SafePath(stage, name), to = SafePath(root, name);
        Directory.CreateDirectory(Path.GetDirectoryName(to));
        if (File.Exists(to)) {
            if (!replace) throw new IOException("目标文件已存在，未覆盖 " + name + "。请检查安装目录。");
            string backup = Path.Combine(stage, Guid.NewGuid().ToString("N") + ".previous");
            File.Replace(from, to, backup);
            undo.Push(() => File.Replace(backup, to, null));
        } else {
            File.Move(from, to);
            undo.Push(() => { File.Move(to, from); CleanEmpty(Path.GetDirectoryName(to)); });
        }
    }

    internal static void Rollback(Stack<Action> undo, Exception cause, string backup) {
        var errors = new List<Exception>{cause};
        while (undo.Count > 0) {
            try { undo.Pop()(); }
            catch (Exception error) { errors.Add(error); }
        }
        if (errors.Count > 1) throw new IOException("部分文件无法还原，请检查备份目录 " + backup, new AggregateException(errors));
    }

    static bool Archive(string name) {
        if (name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0) return false;
        return (name.StartsWith("python-") && name.EndsWith("-amd64.zip")) ||
               (name.StartsWith("sciauto-") && name.EndsWith(".whl"));
    }

    // The package supplies a default for Docker Compose. An edited file belongs to the user.
    internal static bool CanRemove(string path) {
        if (Path.GetFileName(path)!="desktop.env") return true;
        return new FileInfo(path).Length < 128 && File.ReadAllText(path)=="# Desktop defaults\n";
    }

    // Only obsolete release archives with their original fingerprint can be retired.
    internal static IEnumerable<string> Retired(string root, IEnumerable<string> previous, IEnumerable<string> names) {
        var current = new HashSet<string>(names,StringComparer.OrdinalIgnoreCase);
        foreach (string row in previous) {
            if (row.Length <= 66 || row.Substring(64,2) != "  ") continue;
            string name = row.Substring(66);
            if (!Archive(name) || current.Contains(name)) continue;
            string path = SafePath(root,name);
            if (!File.Exists(path)) continue;
            using (var stream=File.OpenRead(path))
                if (!Setup.MatchesInstalledBinary(stream,row.Substring(0,64))) continue;
            yield return path;
        }
    }

    static bool Identical(string source,string target) {
        if (!File.Exists(target)) return false;
        using (var hash=new System.Security.Cryptography.SHA256Cng())
        using (var staged=File.OpenRead(source))
        using (var existing=File.OpenRead(target))
            return staged.Length==existing.Length && hash.ComputeHash(staged).SequenceEqual(hash.ComputeHash(existing));
    }

    // A previous uninstall can leave edited Compose settings, with no registration.
    // Confirm the existing file before stopping any tray and keep it stable through registration.
    internal static FileStream HoldEnvironment(string root, string expected, Func<string,bool> confirm) {
        RejectLink(Path.GetDirectoryName(root));
        string path=SafePath(root,"desktop.env");
        if (!File.Exists(path)) {
            if (expected!=null) throw new IOException("已核对的 desktop.env 不存在，请重新检查。");
            return null;
        }
        var stream=File.OpenRead(path);
        try {
            if (CanRemove(path))
                throw new IOException("安装目录中已有默认 desktop.env，请先核对文件来源。");
            bool approved=expected!=null ? Setup.MatchesInstalledBinary(stream,expected) :
                confirm!=null && confirm(path);
            if (!approved) throw new IOException("未确认沿用 desktop.env。原配置未更改。");
            return stream;
        } catch { stream.Dispose(); throw; }
    }

    internal static void Publish(string stage, string root, IEnumerable<string> names, Action register,
                                 bool upgrade=true, string[] previous=null, bool retryMigration=false,
                                 FileStream retained=null) {
        var undo = new Stack<Action>();
        bool created = !Directory.Exists(root);
        var owned = new HashSet<string>(StringComparer.OrdinalIgnoreCase){Maintenance};
        if (previous != null)
            foreach (string row in previous.Where(r => r.Length>66)) owned.Add(row.Substring(66));
        try {
            if (upgrade && previous != null) {
                foreach (string path in Retired(root,previous,names)) {
                    string saved = Path.Combine(stage,Guid.NewGuid().ToString("N")+".previous");
                    File.Move(path,saved);
                    undo.Push(() => File.Move(saved,path));
                }
            }
            foreach (string name in names) {
                // Never adopt an unrelated file during a fresh install. For an update,
                // keep an owned, byte-identical archive in place, even if open for reading.
                bool reuse = retryMigration || (upgrade && Archive(name) && owned.Contains(name));
                if (reuse && Identical(SafePath(stage,name),SafePath(root,name))) continue;
                if (name=="desktop.env" && (upgrade || retained!=null)) {
                    string path=SafePath(root,name);
                    if (retained!=null && !String.Equals(retained.Name,path,StringComparison.OrdinalIgnoreCase))
                        throw new IOException("配置路径已变化，请重新核对。");
                    if (File.Exists(path)) continue;
                }
                bool replace = upgrade && (previous==null || previous.Length==0 || owned.Contains(name));
                ReplaceOne(stage,root,name,undo,replace);
            }
            register();
        } catch (Exception error) {
            Rollback(undo,error,stage);
            if (created) CleanEmpty(root);
            throw;
        }
    }

    static IEnumerable<string> Files() {
        return PortablePayload.Index("SCIAuto.installed.sha256").Select(row => row.Substring(66));
    }

    static bool StageEnvironment(string stage) {
        string env=SafePath(Root,"desktop.env");
        if (!File.Exists(env) || CanRemove(env)) return false;
        File.Copy(env,Path.Combine(stage,"desktop.env"),true);
        return true;
    }

    internal static void Install(string package, Action<string> report, string migrateCode=null, FileStream retained=null) {
        string parent = Path.GetDirectoryName(Root);
        RejectLink(parent);
        RejectLink(Root);
        bool upgrade = migrateCode==null && UserRegistration.Registered;
        Directory.CreateDirectory(parent);
        string stage = Path.Combine(parent,"SCIAuto-" + Guid.NewGuid().ToString("N"));
        PortablePayload.Extract(package,stage,report,false);
        bool committed = false;
        try {
            WriteMaintenance(stage);
            bool preserve = upgrade || retained!=null || (migrateCode!=null && StageEnvironment(stage));
            var prior=UserRegistration.PreviousFiles();
            Action<Action,bool> publish = (commit,retry) => {
                report(upgrade ? "正在更新工作台文件…" : "正在安装工作台文件…");
                Publish(stage, Root, Files().Concat(new[]{Maintenance}), () => {
                    if (!Setup.PayloadMatches(Root,PortablePayload.Index("SCIAuto.installed.sha256"),preserve))
                        throw new InvalidDataException("安装后的文件校验失败。");
                    report("正在登记应用并创建快捷方式…");
                    UserRegistration.Apply(commit,migrateCode);
                },upgrade,prior,retry,retained);
            };
            if (migrateCode==null) publish(null,false);
            else LegacyMigration.Transfer(migrateCode,report,commit =>
                UserRegistration.PublishMigration(migrateCode,retry=>publish(commit,retry)));
            committed = true;
        } finally {
            // Never remove a backup after a failed rollback.
            if (Directory.Exists(stage)) CleanStage(stage, committed || !Directory.EnumerateFiles(stage,"*.previous").Any());
        }
    }

    static void CleanStage(string stage, bool safe) {
        if (!safe) return;
        try { Directory.Delete(stage,true); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    static void RemoveFiles() {
        string parent = Path.GetDirectoryName(Root);
        RejectLink(parent);
        var paths = Files().Select(name=>SafePath(Root,name)).Where(File.Exists).Where(CanRemove).ToArray();
        var undo = new Stack<Action>();
        string stage = Path.Combine(parent,"SCIAuto-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(stage);
        try {
            foreach (string path in paths) {
                string saved = Path.Combine(stage,Guid.NewGuid().ToString("N"));
                File.Move(path, saved);
                undo.Push(() => File.Move(saved, path));
            }
            // Windows keeps the running image open. Retire only this small maintenance
            // executable to the current user's temporary directory for normal OS cleanup.
            string self = SafePath(Root,Maintenance);
            string temp = Path.Combine(Path.GetTempPath(),"SCIAuto-" + Guid.NewGuid().ToString("N") + ".tmp");
            File.Move(self,temp);
            undo.Push(() => File.Move(temp,self));
            UserRegistration.Remove();
        } catch (Exception error) {
            Rollback(undo,error,stage);
            CleanEmpty(stage);
            throw;
        }
        CleanStage(stage,true);
        foreach (string dir in paths.Select(Path.GetDirectoryName).Distinct().OrderByDescending(d=>d.Length)) {
            for (string p=dir; p.Length >= Root.Length; p=Path.GetDirectoryName(p)) CleanEmpty(p);
        }
        CleanEmpty(Root);
    }

    internal static int Uninstall(Action stopTray) {
        if (!UserRegistration.Registered ||
            !Application.ExecutablePath.Equals(SafePath(Root,Maintenance),StringComparison.OrdinalIgnoreCase))
            return 1;
        if (MessageBox.Show("卸载 SCIAuto 和快捷方式？项目、配置和专用运行环境将保留。", "卸载 SCIAuto",
               MessageBoxButtons.OKCancel, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.OK)
            return 1602;
        if (!UserRegistration.Registered) return 1;
        stopTray();
        RemoveFiles();
        return 0;
    }
}
