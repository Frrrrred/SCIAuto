// Offline inventory only. Derive names from a bounded, pinned tree, never from
// receipt paths. The ordinary venv and custom environments are outside this lane.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using Microsoft.Win32.SafeHandles;

internal static class RetiredEnvironment {
    const string Prefix = "python-recovered-";
    const string Ownership = "python-ownership";
    const string DateFormat = "yyyy-MM-dd'T'HH:mm:ss'Z'";
    static readonly Regex Home = new Regex(@"\Apython-recovered-[a-z0-9_]{8}\z");
    static readonly Regex Env = new Regex(@"\Avenv-[0-9a-f]{16}\z");
    static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
    static readonly StringComparison IgnoreCase = StringComparison.OrdinalIgnoreCase;

    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr FindFirstStreamW(string path, int level, [Out] byte[] data, int flags);
    [DllImport("kernel32.dll")]
    static extern bool FindClose(IntPtr handle);

    [DllImport("kernel32.dll", SetLastError=true)]
    static extern SafeProcessHandle OpenProcess(int access, bool inherit, int pid);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool QueryFullProcessImageName(SafeProcessHandle handle, int flags, StringBuilder path, ref int size);

    static void Need(bool ok) {
        if (!ok) throw new IOException("无法核实环境归属和内容。");
    }

    internal static void CheckDirectoryStreams(string dir) {
        // No default stream on NTFS directories. Only EOF proves that there
        // is no additional user data before an empty directory is removed.
        var handle = FindFirstStreamW(dir, 0, new byte[600], 0);
        if (handle != new IntPtr(-1)) {
            FindClose(handle);
            throw new IOException("目录存在额外的数据流。");
        }
        Need(Marshal.GetLastWin32Error() == 38);
    }

    static void Folder(string path, Action<string> action) {
        bool seen = false;
        UninstallInventory.Visit(path, dir => {
            CheckDirectoryStreams(dir);
            seen = true;
            action(dir);
        });
        Need(seen);
    }

    static string Hash(Stream file) {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "").ToLowerInvariant();
    }

    static FileStream Plain(string path, FileShare share) {
        var attrs = File.GetAttributes(path);
        Need((attrs & (FileAttributes.Directory | FileAttributes.ReparsePoint | FileAttributes.Offline)) == 0);
        var file = new FileStream(path, FileMode.Open, FileAccess.Read, share);
        try {
            Need(UninstallInventory.SingleFile(file));
            return file;
        } catch { file.Dispose(); throw; }
    }

    static string Read(FileStream file, int limit) {
        Need(file.Length > 0 && file.Length <= limit);
        using (var reader = new BinaryReader(file, Utf8, true)) {
            byte[] data = reader.ReadBytes((int)file.Length);
            Need(data.Length == file.Length);
            return Utf8.GetString(data);
        }
    }

    static bool Present(string path) {
        try { File.GetAttributes(path); return true; }
        catch (FileNotFoundException) { return false; }
        catch (DirectoryNotFoundException) { return false; }
    }

    static string Full(string path) {
        Need(!String.IsNullOrEmpty(path) && Regex.IsMatch(path, @"\A[A-Za-z]:\\[^:]+\z") &&
            path == Path.GetFullPath(path) && path.TrimEnd(' ', '.', '\\') == path);
        return path;
    }

    static bool Overlap(string a, string b) {
        return (a+"\\").StartsWith(b+"\\", IgnoreCase) || (b+"\\").StartsWith(a+"\\", IgnoreCase);
    }

    sealed class References {
        internal string Previous;
        readonly string settings;
        readonly List<string> paths = new List<string>();

        internal References(string state) {
            foreach (string marker in new[]{"reinstall-python.json", "local-server.json", "host-pair-daemon.json"})
                Need(!Present(Path.Combine(state, marker)));
            string text;
            using (var profile = Plain(Path.Combine(state, "setup-profile.json"), FileShare.Read))
                text = Read(profile, 1024*1024);
            var keys = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (Match m in Regex.Matches(text, @"(?:\{|,)\s*""((?:\\.|[^""\\])*)""\s*:"))
                Need(!m.Groups[1].Value.Contains("\\") && keys.Add(m.Groups[1].Value));
            var config = new JavaScriptSerializer { RecursionLimit = 16 }.Deserialize<Dictionary<string,object>>(text);
            Need(config != null && Object.Equals(Field(config, "schemaVersion"), 1));
            string mode = Field(config, "mode") as string;
            Need(mode == "local-python" || mode == "local-docker");
            string active = Field(config, "pythonRecoveryRoot") as string;
            Need(active != null && Home.IsMatch(active));
            paths.Add(Path.Combine(state, active));
            paths.Add(Full(Field(config, "projectsDir") as string));
            foreach (string field in new[]{"venvDir", "venvPython", "basePython"})
                if (mode == "local-python" || config.ContainsKey(field))
                    paths.Add(Full(Field(config, field) as string));
            Previous = Field(config, "previousVenvDir") as string;
            config.Remove("previousVenvDir");
            settings = new JavaScriptSerializer().Serialize(config);
            foreach (string key in new[]{"VIRTUAL_ENV", "CONDA_PREFIX", "SCIAUTO_PYTHON", "PYTHONHOME"}) {
                string value = Environment.GetEnvironmentVariable(key);
                if (!String.IsNullOrEmpty(value)) paths.Add(Full(value));
            }
            // An executable can still be mapped after its original handle is
            // closed. FileShare.None alone does not identify a live interpreter.
            foreach (string name in new[]{"python", "pythonw"}) {
                foreach (var process in Process.GetProcessesByName(name)) {
                    using (process)
                    using (var handle = OpenProcess(0x1000, false, process.Id)) {
                        if (handle.IsInvalid && Marshal.GetLastWin32Error() == 87) continue;
                        int size = 32768;
                        var exe = new StringBuilder(size);
                        Need(!handle.IsInvalid && QueryFullProcessImageName(handle, 0, exe, ref size));
                        paths.Add(exe.ToString());
                    }
                }
            }
        }

        static object Field(Dictionary<string,object> config, string key) {
            object value;
            config.TryGetValue(key, out value);
            return value;
        }

        internal bool Used(string home) {
            if (settings.IndexOf(Path.GetFileName(home), IgnoreCase) >= 0) return true;
            if (paths.Any(path => Overlap(path, home))) return true;
            return new[]{"PATH", "PYTHONPATH"}.Any(key =>
                (Environment.GetEnvironmentVariable(key) ?? "").IndexOf(home, IgnoreCase) >= 0);
        }
    }

    // The Python writer emits compact sorted JSON, UTF-8 and a single final LF.
    // Windows filenames cannot contain quotes, separators or control characters.
    static string Quote(string value) {
        Need(!value.Contains("\"") && !value.Any(Char.IsControl));
        return "\"" + value.Replace("\\", "\\\\") + "\"";
    }

    sealed class Tree {
        internal readonly MaintenanceGroup Group = new MaintenanceGroup();
        readonly SortedDictionary<string,string> files = new SortedDictionary<string,string>(StringComparer.Ordinal);
        readonly SortedSet<string> folders = new SortedSet<string>(StringComparer.Ordinal);
        readonly string state;
        long bytes;

        internal Tree(string path) { state = path; }

        void Record(string path, string name) {
            Need(files.Count < 20000);
            using (var stream = Plain(path, FileShare.None)) {
                long size = stream.Length;
                bytes += size;
                Need(size <= 256L*1024*1024 && bytes <= 2L*1024*1024*1024);
                string hash = Hash(stream);
                Group.Digests.Add(path.Substring(state.Length+1), hash);
                files.Add(name, "{\"path\":" + Quote(name) + ",\"sha256\":" + Quote(hash) +
                    ",\"size\":" + size.ToString(CultureInfo.InvariantCulture) + "}");
            }
        }

        static bool Recognized(string name) {
            if (name == "pyvenv.cfg" || name == ".gitignore") return true;
            if (name.StartsWith("Scripts/", StringComparison.Ordinal))
                return Regex.IsMatch(name, @"\AScripts/(?:activate(?:\.bat|\.fish)?|Activate\.ps1|deactivate\.bat|pythonw?\.exe|sciauto-(?:workbench|cli|research-mcp)\.cmd)\z");
            return name.StartsWith("Lib/site-packages/", StringComparison.Ordinal) &&
                !Regex.IsMatch(name, @"(?:^|/)(?:\.sciauto|\.git|\.env|credentials)(?:/|$)|\.(?:mrcs?|eer|ckpt|pt|npz|npy|h5|sqlite3?|pem|key)\z",
                    RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
        }

        void Walk(string folder, string prefix, int depth) {
            Need(depth <= 32);
            foreach (string path in Directory.EnumerateFileSystemEntries(folder)) {
                string leaf = Path.GetFileName(path), name = prefix + leaf;
                Need(leaf.TrimEnd(' ', '.') == leaf && leaf.IndexOfAny(Path.GetInvalidFileNameChars()) < 0);
                var attrs = File.GetAttributes(path);
                Need((attrs & (FileAttributes.ReparsePoint | FileAttributes.Offline)) == 0);
                if ((attrs & FileAttributes.Directory) != 0) {
                    Need(folders.Count < 8192 && folders.Add(name));
                    Folder(path, dir => Walk(dir, name + "/", depth + 1));
                } else {
                    Need(Recognized(name));
                    Record(path, name);
                }
            }
        }

        void Match(string text, string home, string venv) {
            const string start = "{\"createdAt\":\"";
            Need(text.StartsWith(start, StringComparison.Ordinal) && text.Length > start.Length + 20);
            string created = text.Substring(start.Length, 20);
            DateTime parsed;
            Need(DateTime.TryParseExact(created, DateFormat, CultureInfo.InvariantCulture, DateTimeStyles.None, out parsed));
            Need(folders.Contains("Lib/site-packages") && folders.Contains("Include"));
            Need(files.Keys.Count(name =>
                Regex.IsMatch(name, @"\ALib/site-packages/sciauto-[^/]+\.dist-info/RECORD\z")) == 1);
            foreach (string name in new[]{"pyvenv.cfg", "Scripts/python.exe", "Scripts/sciauto-workbench.cmd",
                                          "Scripts/sciauto-cli.cmd", "Scripts/sciauto-research-mcp.cmd"})
                Need(files.ContainsKey(name));
            string expected = start + created + "\",\"directories\":[" + String.Join(",", folders.Select(Quote)) +
                "],\"files\":[" + String.Join(",", files.Values) + "],\"kind\":\"sciauto-recovered-python\",\"root\":" +
                Quote(home) + ",\"schemaVersion\":1,\"state\":" + Quote(state) + ",\"venv\":" + Quote(venv) + "}\n";
            Need(text == expected);
        }

        internal void Inspect(string folder, References refs) {
            string home = Path.GetFileName(folder);
            string receipt = Path.Combine(Ownership, home+".json");
            string text;
            using (var stream = Plain(Path.Combine(state, receipt), FileShare.None)) {
                text = Read(stream, 4*1024*1024);
                stream.Position = 0;
                Group.Digests.Add(receipt, Hash(stream));
            }
            string[] children = Directory.EnumerateFileSystemEntries(folder).Take(2).ToArray();
            Need(children.Length == 1 && Env.IsMatch(Path.GetFileName(children[0])));
            string venv = children[0];
            Folder(venv, dir => Walk(dir, "", 0));
            Match(text, home, Path.GetFileName(venv));
            bool previous = !String.IsNullOrEmpty(refs.Previous) && Overlap(venv, refs.Previous);
            Group.Id = "venv-" + home.Substring(Prefix.Length);
            Group.PackageRoot = false;
            Group.Directories.Add(home);
            string relative = venv.Substring(state.Length + 1);
            Group.Directories.Add(relative);
            Group.Directories.AddRange(folders.Select(p => Path.Combine(relative, p.Replace('/', '\\'))));
            Group.Title = (previous ? "上一个独立 Python 环境 " : "已退役的独立 Python 环境 ") + home.Substring(Prefix.Length);
            Group.Description = "清理后无法切回此环境。请确认没有其他应用或任务使用它。";
            Group.Path = venv;
        }
    }

    static bool Uncertain(Exception e) {
        return e is IOException || e is ArgumentException || e is UnauthorizedAccessException ||
            e is FormatException || e is InvalidCastException || e is OverflowException ||
            e is System.ComponentModel.Win32Exception || e is System.Security.SecurityException ||
            e is InvalidOperationException || e is NotSupportedException || e is CryptographicException;
    }

    internal static List<MaintenanceGroup> Scan(string state) {
        var result = new List<MaintenanceGroup>();
        var reasons = new SortedSet<string>(StringComparer.Ordinal);
        try {
            Folder(Full(state), root => {
                var homes = Directory.EnumerateFileSystemEntries(root, Prefix + "*")
                    .Where(p => Home.IsMatch(Path.GetFileName(p))).Take(33).ToArray();
                if (homes.Length == 0) return;
                Need(homes.Length <= 32);
                var refs = new References(root);
                foreach (string path in homes.OrderBy(p => p, StringComparer.Ordinal)) {
                    if (refs.Used(path)) { reasons.Add("当前配置、工程或其他环境引用"); continue; }
                    try {
                        var tree = new Tree(root);
                        Folder(Path.Combine(root, Ownership), dir =>
                            Folder(path, home => tree.Inspect(home, refs)));
                        result.Add(tree.Group);
                    } catch (Exception e) {
                        if (!Uncertain(e)) throw;
                        reasons.Add("缺少有效归属回执、内容变化或文件占用");
                    }
                }
            });
        } catch (Exception e) {
            if (!Uncertain(e)) throw;
            result.Clear();
            reasons.Add("配置、运行记录或待重建状态尚不能安全确认");
        }
        if (reasons.Count != 0) result.Add(new MaintenanceGroup {
            Id = "venv-kept", Path = state, Title = "保留其他 Python 环境", RetainedBytes = -1,
            Description = "没有读取外部环境内容。", Unavailable = String.Join("、", reasons)
        });
        return result;
    }
}
