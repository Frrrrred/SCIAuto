using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

// One verified cabinet for the user install and the explicit portable action.
// A failed MSI transaction is never retried via extraction.
internal static class PortablePayload {
    [DllImport("msi.dll", CharSet = CharSet.Unicode)]
    static extern uint MsiOpenDatabase(string file, IntPtr mode, out uint database);
    [DllImport("msi.dll", CharSet = CharSet.Unicode)]
    static extern uint MsiDatabaseOpenView(uint database, string sql, out uint view);
    [DllImport("msi.dll")]
    static extern uint MsiViewExecute(uint view, uint parameters);
    [DllImport("msi.dll")]
    static extern uint MsiViewFetch(uint view, out uint record);
    [DllImport("msi.dll")]
    static extern uint MsiRecordReadStream(uint record, uint field, [Out] byte[] data, ref uint size);
    [DllImport("msi.dll")]
    static extern uint MsiCloseHandle(uint handle);

    static void Check(uint result) {
        if (result != 0) throw new InvalidDataException("无法读取安装文件，错误代码 " + result + "。");
    }

    static void CopyCabinet(string msi, string cabinet) {
        uint db = 0, view = 0, row = 0;
        try {
            Check(MsiOpenDatabase(msi, IntPtr.Zero, out db));
            Check(MsiDatabaseOpenView(db, "SELECT Data FROM _Streams WHERE Name='SCIAutoPayload'", out view));
            Check(MsiViewExecute(view, 0));
            Check(MsiViewFetch(view, out row));
            using (var output = new FileStream(cabinet, FileMode.CreateNew, FileAccess.Write, FileShare.None)) {
                byte[] buffer = new byte[65536];
                while (true) {
                    uint size = (uint)buffer.Length;
                    Check(MsiRecordReadStream(row, 1, buffer, ref size));
                    if (size == 0) break;
                    output.Write(buffer, 0, (int)size);
                }
            }
        } finally {
            if (row != 0) MsiCloseHandle(row);
            if (view != 0) MsiCloseHandle(view);
            if (db != 0) MsiCloseHandle(db);
        }
    }

    static void Expand(string folder) {
        var info = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"expand.exe"),
            "payload.cab -F:* files") {
            WorkingDirectory = folder, UseShellExecute = false, CreateNoWindow = true
        };
        using (var proc = Process.Start(info)) {
            proc.WaitForExit();
            if (proc.ExitCode != 0) throw new IOException("解压失败，请检查目录权限和剩余空间。");
        }
    }

    internal static string[] Index(string name) {
        using (var stream = typeof(PortablePayload).Assembly.GetManifestResourceStream(name)) {
            if (stream == null) throw new InvalidDataException("缺少安装文件清单。");
            using (var reader = new StreamReader(stream, Encoding.UTF8))
                return reader.ReadToEnd().Split(new[]{'\r','\n'}, StringSplitOptions.RemoveEmptyEntries);
        }
    }

    static void Assemble(string files, string output, string[] map) {
        for (int i=1; i<map.Length; ++i) {
            string[] pair = map[i].Split('\t');
            if (pair.Length != 2 || pair[0] != Path.GetFileName(pair[0]) || Path.IsPathRooted(pair[1]))
                throw new InvalidDataException("安装文件名无效。");
            string path = Path.GetFullPath(Path.Combine(output, pair[1]));
            if (!path.StartsWith(output + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("安装文件路径无效。");
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.Move(Path.Combine(files,pair[0]), path);
        }
        string[] index = Index("SCIAuto.installed.sha256");
        if (map.Length != index.Length + 1 || !Setup.PayloadMatches(output,index))
            throw new InvalidDataException("工作台文件校验失败。");
    }

    internal static bool Allowed(string destination) {
        string path = Path.GetFullPath(destination).TrimEnd('\\','/');
        string install = Setup.InstallDirectory;
        return Path.GetDirectoryName(path) != null &&
            !path.Equals(install,StringComparison.OrdinalIgnoreCase) &&
            !path.StartsWith(install + "\\",StringComparison.OrdinalIgnoreCase);
    }

    internal static string Extract(string msi, string target, Action<string> report, bool portable = true) {
        if (!Allowed(target)) throw new IOException("请选择正式安装目录以外的文件夹。");
        target = Path.GetFullPath(target).TrimEnd('\\','/');
        if (Directory.Exists(target) || File.Exists(target))
            throw new IOException("目标目录已存在。请更换位置或打开原有文件夹。");
        string[] map = Index("SCIAuto.portable.index");
        string temp = Path.Combine(Path.GetDirectoryName(target), "SCIAuto-" + Guid.NewGuid().ToString("N"));
        string files = Path.Combine(temp,"files"), output = Path.Combine(temp,"app");
        Directory.CreateDirectory(temp);
        try {
            report(portable ? "正在核对免安装包…" : "正在核对安装包…");
            using (var input = File.OpenRead(msi)) {
                if (map.Length < 2 || !Setup.MatchesInstalledBinary(input,map[0]))
                    throw new InvalidDataException("安装包与清单不匹配。");
                CopyCabinet(msi,Path.Combine(temp,"payload.cab"));
            }
            report("正在解压工作台…");
            Directory.CreateDirectory(files);
            Expand(temp);
            report("正在逐项校验工作台文件…");
            Assemble(files,output,map);
            Directory.Move(output,target);
            return Path.Combine(target,"SCIAuto.exe");
        } finally {
            try { Directory.Delete(temp,true); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }
}
