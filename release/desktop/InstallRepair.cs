// Repair is an add-only transaction. The registry never contributes a path.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Win32.SafeHandles;

internal sealed class InstallRepair {
    const string Maintenance = "SCIAutoMaintenance.exe";
    const string Index = "SCIAuto.installed.sha256";
    readonly string root;
    readonly string[] index;
    readonly Dictionary<string,string> expected = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
    readonly Dictionary<string,string> observed = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);

    InstallRepair() {
        root = Setup.InstallDirectory;
        index = PortablePayload.Index(Index);
        CheckRegistration();
        foreach (string row in index) {
            Require(row != null && row.Length > 66 && row.Substring(64,2) == "  ");
            Add(row.Substring(66),row.Substring(0,64));
        }
        Require(expected.ContainsKey("SCIAuto.exe"));
        Add(Maintenance,UserInstall.MaintenanceDigest());
    }

    static void Require(bool ok) {
        if (!ok) throw new IOException("无法核对同版安装记录或文件内容。请使用最初安装的同一份安装包重新检查。");
    }

    static bool Uncertain(Exception e) {
        return e is IOException || e is InvalidDataException || e is ArgumentException ||
            e is UnauthorizedAccessException || e is NotSupportedException || e is InvalidOperationException ||
            e is System.Security.SecurityException || e is CryptographicException;
    }

    void CheckRegistration() {
        Require(UserRegistration.Registered && index.Length > 0 && index.SequenceEqual(UserRegistration.PreviousFiles()));
    }

    void Add(string name, string digest) {
        Require(Regex.IsMatch(digest, @"\A[0-9a-f]{64}\z"));
        name = name.Replace('\\','/');
        foreach (string part in name.Split('/'))
            Require(part.Length > 0 && part.TrimEnd(' ','.') == part && part.IndexOfAny(Path.GetInvalidFileNameChars()) < 0);
        Require(!expected.ContainsKey(name));
        expected.Add(name,digest);
    }

    internal static bool SameRelease() {
        try { new InstallRepair(); return true; }
        catch (Exception) { return false; }
    }

    internal string[] Missing { get { return Names("missing"); } }
    internal string[] Preserved { get { return Names("protected"); } }
    internal string[] Changed { get { return observed.Where(p=>p.Value.Length==64 && p.Value!=expected[p.Key]).Select(p=>p.Key).ToArray(); } }
    internal int Verified { get { return observed.Count(p=>p.Value==expected[p.Key]); } }
    internal bool CanRepair { get { return Missing.Length>0; } }
    internal bool EnvironmentMissing { get { return observed.ContainsValue("missing-config"); } }
    internal string Summary {
        get { return "已核验 " + Verified + " 项，待补回 " + Missing.Length + " 项，已修改 " + Changed.Length +
                     " 项，保留 " + Preserved.Length + " 项。仅补回缺失的程序文件。" +
                     (EnvironmentMissing ? "\n缺少 desktop.env，本次修复不会重建此配置。" : "现有配置与工程不变。"); }
    }

    string[] Names(string kind) { return observed.Where(p=>p.Value==kind).Select(p=>p.Key).ToArray(); }

    static void Folder(string path, Action action) {
        bool found = false;
        UninstallInventory.Visit(path, dir => { found = true; action(); });
        Require(found);
    }

    // Hold every ancestor against replacement. A missing installation root
    // is not enough evidence for an in-place repair.
    static void Pinned(DirectoryInfo dir, Action action) {
        if (dir.Parent==null) { action(); return; }
        Pinned(dir.Parent, () => Folder(dir.FullName, action));
    }

    static bool Present(string path) {
        try {
            var flags = File.GetAttributes(path);
            Require((flags & (FileAttributes.ReparsePoint | FileAttributes.Offline))==0);
            return true;
        } catch (FileNotFoundException) { return false; }
          catch (DirectoryNotFoundException) { return false; }
    }

    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool CreateDirectory(string path, IntPtr security);

    static void At(string directory, string name, List<string> created, Action<string> file) {
        int slash = name.IndexOf('/');
        if (slash < 0) { file(Path.Combine(directory,name)); return; }
        string child = Path.Combine(directory,name.Substring(0,slash));
        if (!Present(child)) {
            if (created==null) return;
            // Never claim a folder created by a concurrent writer.
            Require(CreateDirectory(child, IntPtr.Zero));
            created.Add(child);
        }
        Folder(child,()=>At(child,name.Substring(slash+1),created,file));
    }

    static string Fingerprint(string path, bool held=false) {
        Require(Present(path));
        using (var stream = File.Open(path,FileMode.Open,FileAccess.Read,held ? FileShare.Read|FileShare.Delete : FileShare.None))
        using (var sha = SHA256.Create()) {
            Require(UninstallInventory.SingleFile(stream));
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","").ToLowerInvariant();
        }
    }

    string State(string name, bool held=false) {
        bool environment = String.Equals(Path.GetFileName(name),"desktop.env",StringComparison.OrdinalIgnoreCase);
        string result = environment ? "missing-config" : "missing";
        try {
            At(root,name,null,path=>{ if (Present(path)) result=environment ? "protected" : Fingerprint(path,held); });
        } catch (Exception e) {
            if (!Uncertain(e)) throw;
            return "protected";
        }
        return result;
    }

    internal static InstallRepair Inspect() {
        var plan = new InstallRepair();
        Pinned(new DirectoryInfo(plan.root), () => {
            foreach (string name in plan.expected.Keys) plan.observed.Add(name,plan.State(name));
            plan.CheckRegistration();
        });
        return plan;
    }

    void Verify(bool repaired) {
        CheckRegistration();
        foreach (var item in observed)
            Require(State(item.Key,repaired && item.Value=="missing")==
                (repaired && item.Value=="missing" ? expected[item.Key] : item.Value));
    }

    // Keep DELETE access on the exact staged file. Denying write/delete
    // sharing prevents a path swap between verification, publish and rollback.
    sealed class Payload : IDisposable {
        [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)]
        static extern SafeFileHandle CreateFile(string name, uint access, FileShare sharing,
            IntPtr security, uint disposition, uint flags, IntPtr template);

        [DllImport("kernel32.dll", SetLastError=true)]
        static extern bool SetFileInformationByHandle(SafeFileHandle file, int kind, byte[] buffer, int length);

        readonly SafeFileHandle handle;
        internal readonly string Name;
        internal bool Published;

        internal Payload(string source, string name, string digest) {
            Name = name;
            Require(Present(source));
            // DELETE | FILE_READ_ATTRIBUTES, OPEN_EXISTING, OPEN_REPARSE_POINT.
            handle = CreateFile(source,0x10080,FileShare.Read,IntPtr.Zero,3,0x00200000,IntPtr.Zero);
            try {
                Require(!handle.IsInvalid && Fingerprint(source,true)==digest);
            } catch { handle.Dispose(); throw; }
        }

        internal void Publish(string destination) {
            Require(!Present(destination));
            // FILE_RENAME_INFO: no replacement, null root, UTF-16 byte count.
            int length = 2*IntPtr.Size;
            byte[] path = Encoding.Unicode.GetBytes(destination);
            var buffer = new byte[length+4+path.Length+2];
            Buffer.BlockCopy(BitConverter.GetBytes(path.Length),0,buffer,length,4);
            Buffer.BlockCopy(path,0,buffer,length+4,path.Length);
            if (!SetFileInformationByHandle(handle,3,buffer,buffer.Length))
                throw new IOException("未能原子补回文件，已停止修复。" + Name,
                    new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error()));
            Published = true;
        }

        internal bool Discard() {
            return SetFileInformationByHandle(handle,4,new byte[]{1},1);
        }

        public void Dispose() { handle.Dispose(); }
    }

    internal string CleanupNotice { get; private set; }

    static void CleanEmpty(string path) {
        try {
            Pinned(new DirectoryInfo(Path.GetDirectoryName(path)), () => {
                if (Present(path)) Directory.Delete(path,false);
            });
        } catch (Exception e) { if (!Uncertain(e)) throw; }
    }

    // Discard only the handles authenticated above. Unknown files, linked
    // files or a mismatched staged payload are never recursively removed.
    void Finish(string stage, List<Payload> files, List<string> created, bool committed) {
        bool failed = false;
        foreach (var file in files) {
            using (file) {
                if (committed && file.Published) continue;
                if (!file.Discard() && file.Published) failed = true;
            }
        }
        if (!committed) foreach (var dir in created.AsEnumerable().Reverse()) CleanEmpty(dir);
        foreach (var path in expected.Keys.Select(n=>Path.GetDirectoryName(Path.Combine(stage,n)))
                  .Distinct().OrderByDescending(p=>p.Length)) {
            for (string dir=path; dir.Length>stage.Length; dir=Path.GetDirectoryName(dir))
                CleanEmpty(dir);
        }
        if (failed) throw new IOException("未能撤回全部补回项，已保留相关文件。请重新检查安装目录。");
    }

    void Publish(string stage, Action<string> report, Action requireIdle) {
        var files = new List<Payload>();
        var created = new List<string>();
        bool committed = false;
        try {
            UserInstall.WriteMaintenance(stage);
            foreach (var item in expected)
                At(stage,item.Key,null,source=>files.Add(new Payload(source,item.Key,item.Value)));
            Require(files.Count==expected.Count);
            report("正在复核安装记录并补回缺失文件…");
            requireIdle();
            Verify(false);
            foreach (var file in files.Where(f=>observed[f.Name]=="missing"))
                At(root,file.Name,created,file.Publish);
            report("正在核对修复后的文件…");
            requireIdle();
            Verify(true);
            committed = true;
        } finally { Finish(stage,files,created,committed); }
    }

    internal void Apply(string msi, Action<string> report, Action requireIdle) {
        CleanupNotice = null;
        Require(CanRepair);
        Pinned(new DirectoryInfo(root), () => {
            requireIdle();
            Verify(false);
            string stage = Path.Combine(Path.GetDirectoryName(root),"SCIAuto-repair-"+Guid.NewGuid().ToString("N"));
            PortablePayload.Extract(msi,stage,report,false);
            try { Folder(stage, () => Publish(stage,report,requireIdle)); }
            finally {
                CleanEmpty(stage);
                if (Directory.Exists(stage)) CleanupNotice = "暂存目录仍有无法确认的文件，已保留 " + stage;
            }
        });
    }
}
