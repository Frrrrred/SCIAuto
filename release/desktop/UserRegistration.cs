using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;
using Microsoft.Win32;

internal static class UserRegistration {
    const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\SCIAuto.Desktop";
    const string Owner = "SCIAuto.Desktop.User.1";

    internal static Dictionary<string,object> Values() {
        string root = Setup.InstallDirectory;
        return new Dictionary<string,object> {
            {"SCIAutoOwner", Owner}, {"InstallLocation", root},
            {"UninstallString", "\"" + Path.Combine(root,"SCIAutoMaintenance.exe") + "\" --uninstall"},
            {"DisplayName", "SCIAuto"}, {"Publisher", "SCIAuto"},
            {"DisplayVersion", typeof(UserRegistration).Assembly.GetName().Version.ToString(3)},
            {"DisplayIcon", "\"" + Path.Combine(root,"SCIAuto.exe") + "\",0"},
            {"NoModify", 1}, {"NoRepair", 1}
        };
    }

    internal static bool Owned(Func<string,object> read) {
        var expected = Values();
        return new[]{"SCIAutoOwner","InstallLocation","UninstallString"}.All(k => expected[k].Equals(read(k)));
    }

    static object Read(RegistryKey key, string name) {
        return key.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
    }

    internal static bool Registered {
        get {
            using (var key = Registry.CurrentUser.OpenSubKey(Key))
                return key != null && Owned(k => Read(key,k));
        }
    }

    // Only a retry with the very same installer can finish a partial registration.
    // A different application, a modified location or an ordinary dual install is never adopted.
    internal static bool MatchesPending(Func<string,object> read,string token) {
        return !String.IsNullOrEmpty(token) && token.Equals(read("PendingMigration")) &&
            Values().All(pair => read(pair.Key)==null || pair.Value.Equals(read(pair.Key)));
    }

    internal static bool Pending(string code) {
        using (var key = Registry.CurrentUser.OpenSubKey(Key))
            return key!=null && MatchesPending(k=>Read(key,k), MigrationToken(code));
    }

    static string MigrationToken(string code) { return code + "/" + UserInstall.MaintenanceDigest(); }

    internal static void PublishMigration(string code, Action<bool> publish) {
        string token=MigrationToken(code);
        using (var key=Registry.CurrentUser.CreateSubKey(Key)) {
            bool retry=MatchesPending(k=>Read(key,k),token);
            if (key.SubKeyCount!=0 || (!retry && key.ValueCount!=0))
                throw new IOException("已有其他卸载记录。若上次迁移意外中断，请用同一安装包重新迁移。");
            key.SetValue("PendingMigration",token);
            try { publish(retry); }
            catch {
                if (!retry && key.ValueCount==1 && token.Equals(Read(key,"PendingMigration")))
                    Registry.CurrentUser.DeleteSubKey(Key,false);
                throw;
            }
            // Both installers have committed. A cleanup error must not undo a completed install.
            try { key.DeleteValue("PendingMigration",false); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            catch (System.Security.SecurityException) { }
        }
    }

    static void Register(Action commit,string sourceCode,Action afterRegistration) {
        var expected = Values();
        expected["Files"] = PortablePayload.Index("SCIAuto.installed.sha256");
        var original = new Dictionary<string,object>();
        using (var existing = Registry.CurrentUser.OpenSubKey(Key,true)) {
            if (afterRegistration!=null && (existing==null || commit!=null || sourceCode!=null))
                throw new IOException("原应用登记已变化，未执行更新。");
            if (commit!=null && (existing==null || !Pending(sourceCode)))
                throw new IOException("迁移记录已更改，请重新打开安装程序。");
            if (commit==null && existing != null && !Owned(k => Read(existing,k)))
                throw new IOException("已存在其他程序的卸载记录，未覆盖。");
            using (var key = existing ?? Registry.CurrentUser.CreateSubKey(Key)) {
                if (existing == null && (key.ValueCount != 0 || key.SubKeyCount != 0))
                    throw new IOException("卸载记录已更改，请重试。");
                try {
                    foreach (var pair in expected) {
                        original.Add(pair.Key, Read(key,pair.Key));
                        key.SetValue(pair.Key,pair.Value);
                    }
                    if (!Owned(k=>Read(key,k))) throw new IOException("未能确认卸载入口。");
                    // Files, shortcuts and HKCU values are still reversible here.
                    if (afterRegistration!=null) afterRegistration();
                    if (commit!=null) commit();
                } catch {
                    foreach (var pair in original) {
                        if (pair.Value == null) key.DeleteValue(pair.Key,false);
                        else key.SetValue(pair.Key,pair.Value);
                    }
                    if (existing == null) Registry.CurrentUser.DeleteSubKey(Key,false);
                    throw;
                }
            }
        }
    }

    internal static string[] PreviousFiles() {
        using (var key = Registry.CurrentUser.OpenSubKey(Key))
            return key != null && Owned(k => Read(key,k)) ? Read(key,"Files") as string[] ?? new string[0] : new string[0];
    }

    static void Unregister() {
        if (!Registered) throw new IOException("卸载信息已更改，请重新打开安装程序。");
        Registry.CurrentUser.DeleteSubKey(Key);
    }

    static LinkSet Links() {
        string programs = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
        string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        if (String.IsNullOrEmpty(programs) || String.IsNullOrEmpty(desktop))
            throw new IOException("无法访问当前用户的开始菜单或桌面。");
        return new LinkSet(Path.Combine(programs,"SCIAuto"),desktop,Setup.InstallDirectory);
    }

    internal static bool ShortcutsMatch() {
        try { return Links().Match(); }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
        catch (COMException) { return false; }
    }

    internal static bool SafeToMigrate() { return Links().SafeToMigrate(); }
    internal static void RestoreShortcuts() {
        var links=Links();
        if (!links.SafeToMigrate()) throw new IOException("快捷方式存在冲突，已保留。请核对同名文件。");
        links.Apply(()=>{
            if (!links.Match()) throw new IOException("快捷方式未通过复核。");
        });
    }
    internal static void Apply(Action commit, string sourceCode, Action afterRegistration=null) {
        Links().Apply(()=>Register(commit,sourceCode,afterRegistration));
    }
    internal static void Remove(List<string> leftovers) {
        if (!Registered) throw new IOException("卸载信息已更改，请重新打开安装程序。");
        Links().Remove(Unregister, leftovers);
    }

    // Inject only shell directories and the registry commit for isolated tests.
    internal sealed class LinkSet {
        readonly string menu, root, target;
        readonly Dictionary<string,string> entries;
        internal LinkSet(string menu, string desktop, string root) {
            this.menu = menu;
            this.root = root;
            target = Path.Combine(root,"SCIAuto.exe");
            entries = new Dictionary<string,string> {
                {Path.Combine(menu,"SCIAuto.lnk"), ""},
                {Path.Combine(menu,"配置 SCIAuto 环境.lnk"), "--configure"},
                {Path.Combine(menu,"停止 SCIAuto.lnk"), "--stop"},
                {Path.Combine(menu,"SCIAuto 迁移与空间.lnk"), "--maintenance"},
                {Path.Combine(desktop,"SCIAuto.lnk"), ""}
            };
        }

        static bool Redirected(string path) {
            try { return (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0; }
            catch (FileNotFoundException) { return false; }
            catch (DirectoryNotFoundException) { return false; }
        }

        string TargetFor(string args) {
            return args=="--maintenance" ? Path.Combine(root,"SCIAutoMaintenance.exe") : target;
        }

        // WScript.Shell can lose non-ANSI characters when reopening a saved
        // shortcut. Use the Unicode shell interface for both names and targets.
        [ComImport, Guid("000214F9-0000-0000-C000-000000000046"),
         InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IShellLinkW {
            void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path, int size, IntPtr data, uint flags);
            void GetIDList(out IntPtr list);
            void SetIDList(IntPtr list);
            void GetDescription(IntPtr text, int size);
            void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
            void GetWorkingDirectory(IntPtr path, int size);
            void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string path);
            void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int size);
            void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
            void GetHotkey(out short key);
            void SetHotkey(short key);
            void GetShowCmd(out int show);
            void SetShowCmd(int show);
            void GetIconLocation(IntPtr path, int size, out int index);
            void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string path, int index);
            void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
            void Resolve(IntPtr window, uint flags);
            void SetPath([MarshalAs(UnmanagedType.LPWStr)] string path);
        }

        static IShellLinkW Shortcut() {
            var clsid = new Guid("00021401-0000-0000-C000-000000000046");
            return (IShellLinkW)Activator.CreateInstance(Type.GetTypeFromCLSID(clsid,true));
        }

        bool IsOurs(string path, string args) {
            if (!File.Exists(path) || Redirected(path)) return false;
            var shortcut = Shortcut();
            try {
                ((IPersistFile)shortcut).Load(path,0);
                var actual = new StringBuilder(260);
                var arguments = new StringBuilder(32768);
                shortcut.GetPath(actual,actual.Capacity,IntPtr.Zero,4); // SLGP_RAWPATH, never resolve
                shortcut.GetArguments(arguments,arguments.Capacity);
                return actual.Length < actual.Capacity-1 &&
                    TargetFor(args).Equals(actual.ToString(),StringComparison.OrdinalIgnoreCase)
                    && args == arguments.ToString();
            } catch (COMException) {
                return false; // Invalid or unreadable links remain user-owned.
            } finally { Marshal.FinalReleaseComObject(shortcut); }
        }

        void Create(string path, string args) {
            string staged = Path.Combine(Path.GetDirectoryName(path),Guid.NewGuid().ToString("N") + ".lnk");
            try {
                var link = Shortcut();
                try {
                    link.SetPath(TargetFor(args));
                    link.SetWorkingDirectory(root);
                    link.SetArguments(args);
                    ((IPersistFile)link).Save(staged,true);
                } finally { Marshal.FinalReleaseComObject(link); }
                if (!IsOurs(staged,args)) throw new IOException("无法验证快捷方式。");
                File.Move(staged,path); // No replacement, including a simultaneous shell edit.
            } finally { File.Delete(staged); }
        }

        internal bool Match() {
            return !Redirected(menu) && entries.All(e => IsOurs(e.Key,e.Value));
        }

        internal bool SafeToMigrate() {
            return !Redirected(menu) && entries.All(e => !Redirected(e.Key) &&
                (!File.Exists(e.Key) || IsOurs(e.Key,e.Value)));
        }

        void RemoveEmptyMenu() {
            if (Directory.Exists(menu) && !Redirected(menu) && !Directory.EnumerateFileSystemEntries(menu).Any())
                Directory.Delete(menu);
        }

        internal void Apply(Action commit) {
            if (Redirected(menu)) throw new IOException("开始菜单目录已重定向，请检查后重试。");
            bool created = !Directory.Exists(menu);
            Directory.CreateDirectory(menu);
            var added = new List<string>();
            try {
                foreach (var entry in entries) {
                    if (IsOurs(entry.Key,entry.Value)) continue;
                    if (File.Exists(entry.Key)) throw new IOException("同名快捷方式指向其他内容，请先移开 " + entry.Key);
                    Create(entry.Key,entry.Value);
                    added.Add(entry.Key);
                }
                commit();
            } catch {
                foreach (string path in added)
                    if (IsOurs(path,entries[path])) File.Delete(path);
                if (created) RemoveEmptyMenu();
                throw;
            }
        }

        internal void Remove(Action commit, List<string> leftovers = null) {
            var moved = new Dictionary<string,string>();
            bool skipMenu = Redirected(menu);
            try {
                foreach (var entry in entries) {
                    if (skipMenu && Path.GetDirectoryName(entry.Key) == menu) continue;
                    if (!IsOurs(entry.Key,entry.Value)) continue;
                    string backup = entry.Key + "." + Guid.NewGuid().ToString("N") + ".tmp";
                    File.Move(entry.Key,backup);
                    moved.Add(entry.Key,backup);
                }
                commit();
            } catch (Exception error) {
                var restore = new Stack<Action>();
                foreach (var pair in moved) restore.Push(() => File.Move(pair.Value,pair.Key));
                UserInstall.Rollback(restore,error,menu);
                throw;
            }
            // Registration is already gone. A locked temporary copy cannot undo that.
            foreach (string backup in moved.Values) {
                try { File.Delete(backup); }
                catch (IOException) { if (leftovers!=null) leftovers.Add(backup); }
                catch (UnauthorizedAccessException) { if (leftovers!=null) leftovers.Add(backup); }
            }
            try { RemoveEmptyMenu(); }
            catch (IOException) { if (leftovers!=null) leftovers.Add(menu); }
            catch (UnauthorizedAccessException) { if (leftovers!=null) leftovers.Add(menu); }
        }
    }
}
