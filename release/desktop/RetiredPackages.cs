// The only removable packages here are interrupted ProvisionAsync staging files.
// Never infer ownership of a runtime, a rollback archive or the user's offline cache.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

internal static class RetiredPackages {
    const FileAttributes Unsafe = FileAttributes.ReparsePoint | FileAttributes.Offline;
    static readonly Regex Work = new Regex(@"\A[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}\z");
    static readonly StringComparison IgnoreCase = StringComparison.OrdinalIgnoreCase;

    static void Require(bool ok) {
        if (!ok) throw new IOException("无法核实目录、安装包或当前配置。");
    }

    static bool Uncertain(Exception e) {
        return e is IOException || e is UnauthorizedAccessException || e is ArgumentException ||
               e is NotSupportedException || e is InvalidOperationException || e is CryptographicException ||
               e is System.Security.SecurityException;
    }

    // Pin the entire local directory chain. The caller separately verifies
    // that this is the standard, current user's desktop state.
    static void VisitState(string state, Action<string> inspect) {
        Require(!String.IsNullOrEmpty(state) && Regex.IsMatch(state, @"\A[A-Za-z]:\\[^:]+\z") &&
            state == Path.GetFullPath(state) && state.EndsWith(@"\SCIAuto\state", IgnoreCase));
        var chain = new Stack<string>();
        for (var dir = new DirectoryInfo(state); dir.Parent != null; dir = dir.Parent) {
            Require(dir.Name.TrimEnd(' ', '.') == dir.Name);
            chain.Push(dir.FullName);
        }
        Require(chain.Count <= 48 && new DriveInfo(Path.GetPathRoot(state)).DriveType == DriveType.Fixed);
        VisitChain(chain, inspect);
    }

    static void VisitChain(Stack<string> chain, Action<string> inspect) {
        UninstallInventory.Visit(chain.Pop(), path => {
            if (chain.Count == 0) inspect(path);
            else VisitChain(chain, inspect);
        });
    }

    static bool Separate(string value, string packages) {
        if (String.IsNullOrWhiteSpace(value) || !Regex.IsMatch(value, @"\A[A-Za-z]:\\[^:]+\z") ||
            value.Contains("~") || value.Any(Char.IsControl)) return false;
        string dir = Path.GetFullPath(value).TrimEnd('\\');
        return dir == value.TrimEnd('\\') && !(dir+"\\").StartsWith(packages+"\\", IgnoreCase) &&
               !(packages+"\\").StartsWith(dir+"\\", IgnoreCase);
    }

    static void CheckProfile(FileStream input, string packages) {
        Require(UninstallInventory.SingleFile(input) && input.Length > 0 && input.Length <= 1024*1024);
        string text;
        using (var reader = new StreamReader(input, new UTF8Encoding(false,true), false, 4096, true))
            text = reader.ReadToEnd();
        var keys = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (Match m in Regex.Matches(text, @"(?:\{|,)\s*""((?:\\.|[^""\\])*)""\s*:"))
            Require(!m.Groups[1].Value.Contains("\\") && keys.Add(m.Groups[1].Value));
        var profile = new JavaScriptSerializer { RecursionLimit = 16 }.Deserialize<Dictionary<string,object>>(text);
        object schema, mode, projects;
        Require(profile != null && profile.TryGetValue("schemaVersion",out schema) && Object.Equals(schema,1));
        Require(profile.TryGetValue("mode",out mode) && ("local-python".Equals(mode) || "local-docker".Equals(mode)));
        Require(profile.TryGetValue("projectsDir",out projects) && Separate(projects as string,packages));
        foreach (var pair in profile) {
            string path = pair.Value as string;
            if (!String.IsNullOrEmpty(path) && Path.IsPathRooted(path)) Require(Separate(path, packages));
        }
        foreach (string key in new[]{"venvDir","basePython","venvPython"}) {
            object value;
            if ("local-python".Equals(mode) || profile.ContainsKey(key))
                Require(profile.TryGetValue(key, out value) && Separate(value as string, packages));
        }
    }

    static bool Inactive(string state) {
        foreach (string marker in new[]{"reinstall-python.json","local-server.json","host-pair-daemon.json"}) {
            try { File.GetAttributes(Path.Combine(state, marker)); return false; }
            catch (FileNotFoundException) { }
        }
        return true;
    }

    // Retained sizes are logical file lengths, never a promise of recoverable disk space.
    // Bound traversal, avoid links, and do not open unrelated files for their contents.
    sealed class Measure {
        int entries;
        internal long Total;
        internal void Add(string path, int depth) {
            Require(++entries <= 65536 && depth < 32);
            var attributes = File.GetAttributes(path);
            Require((attributes & Unsafe) == 0);
            if ((attributes & FileAttributes.Directory) != 0) {
                UninstallInventory.Visit(path, dir => {
                    foreach (string child in Directory.EnumerateFileSystemEntries(dir)) Add(child, depth+1);
                });
            } else Total = checked(Total + new FileInfo(path).Length);
        }
    }

    static void Report(List<MaintenanceGroup> groups, string state, string name, string title, string reason) {
        string path = Path.Combine(state,name);
        var row = new MaintenanceGroup { Id="pkg-"+name, Path=path, Title=title, Unavailable=reason,
            Description="按文件长度统计，保留全部内容。" };
        try {
            UninstallInventory.Visit(path, folder => {
                var size = new Measure();
                foreach (string child in Directory.EnumerateFileSystemEntries(folder)) size.Add(child,0);
                row.RetainedBytes = size.Total;
                groups.Add(row);
            });
        } catch (Exception e) {
            if (!Uncertain(e)) throw;
            row.RetainedBytes = -1;
            groups.Add(row);
        }
    }

    sealed class Inventory {
        readonly DateTime cutoff = DateTime.UtcNow.AddDays(-7);
        readonly MaintenanceGroup choice, kept;
        long hashed;

        internal Inventory(string packages) {
            choice = new MaintenanceGroup {
                Id="pkg-temporary", Path=packages, PackageRoot=true, Title="依赖安装临时包",
                Description="仅含已满七天、独占校验通过的安装器暂存副本。保留离线源包和已安装的工具。"
            };
            kept = new MaintenanceGroup {
                Id="pkg-kept", Path=packages, PackageRoot=true, Title="保留其他安装包",
                Description="包含离线源包、近期暂存、文件占用或无法确认归属的内容。", Unavailable="不满足临时包清理条件。"
            };
        }

        bool Old(FileSystemInfo info) {
            info.Refresh();
            return info.Exists && (info.Attributes & Unsafe) == 0 &&
                info.CreationTimeUtc <= cutoff && info.LastWriteTimeUtc <= cutoff;
        }

        bool Match(string folder) {
            if (!Old(new DirectoryInfo(folder))) return false;
            var entries = Directory.EnumerateFileSystemEntries(folder).Take(2).ToArray();
            if (entries.Length != 1) return false;
            var file = new FileInfo(entries[0]);
            var pin = ProvisionPins.All.Values.FirstOrDefault(p => p.Name == file.Name);
            if (pin == null || !Old(file) || file.Length != pin.Bytes) return false;
            hashed += pin.Bytes;
            if (hashed > 2L*1024*1024*1024) return false;
            using (var input = new FileStream(file.FullName,FileMode.Open,FileAccess.Read,FileShare.None))
            using (var sha = SHA256.Create()) {
                if (!UninstallInventory.SingleFile(input) || input.Length != pin.Bytes) return false;
                string digest = BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant();
                if (digest != pin.Digest || !Old(file) || !Old(new DirectoryInfo(folder))) return false;
                choice.Digests.Add(Path.Combine(Path.GetFileName(folder), file.Name), digest);
                return true;
            }
        }

        bool Candidate(string item) {
            if (!Work.IsMatch(Path.GetFileName(item))) return false;
            bool matched = false;
            try { UninstallInventory.Visit(item, path => matched = Match(path)); }
            catch (Exception e) { if (!Uncertain(e)) throw; }
            return matched;
        }

        void Collect(bool enabled) {
            var size = new Measure();
            var entries = Directory.EnumerateFileSystemEntries(choice.Path).Take(513).ToArray();
            Require(entries.Length <= 512);
            bool retained = false;
            foreach (string item in entries.OrderBy(p => p, StringComparer.Ordinal)) {
                if (enabled && Candidate(item)) continue;
                retained = true;
                size.Add(item,0);
            }
            if (retained) kept.RetainedBytes = size.Total;
            else kept.Unavailable = null;
        }

        void Review(string state) {
            string profile = Path.Combine(state,"setup-profile.json");
            try {
                Require(Inactive(state) && (File.GetAttributes(profile) & (Unsafe | FileAttributes.Directory)) == 0);
                using (var input = File.OpenRead(profile)) {
                    CheckProfile(input, choice.Path);
                    Collect(true);
                    Require(Inactive(state));
                }
            } catch (Exception e) {
                if (!Uncertain(e)) throw;
                choice.Digests.Clear();
                kept.Unavailable = "当前配置、运行状态或文件归属无法核实。";
                Collect(false);
            }
        }

        internal void Append(string state, List<MaintenanceGroup> groups) {
            try {
                UninstallInventory.Visit(choice.Path, folder => {
                    Review(state);
                    if (choice.Digests.Count > 0) groups.Add(choice);
                    if (kept.Unavailable != null) groups.Add(kept);
                });
            } catch (Exception e) {
                if (!Uncertain(e)) throw;
                kept.RetainedBytes = -1;
                kept.Unavailable = "目录含链接、超出检查范围或无法读取。";
                groups.Add(kept);
            }
        }
    }

    internal static List<MaintenanceGroup> Scan(string state) {
        var groups = new List<MaintenanceGroup>();
        try {
            VisitState(state, root => {
                Report(groups, root, "runtimes", "保留专用 Python 运行时", "可能仍被现有环境引用，缺少完整退役凭据。");
                Report(groups, root, "rollback", "保留回滚资料", "无法核实每个恢复点所需的路径和独立主本。");
                new Inventory(Path.Combine(Path.GetDirectoryName(root),"packages")).Append(root, groups);
            });
        } catch (Exception e) {
            if (!Uncertain(e)) throw;
            groups.Clear();
        }
        return groups;
    }
}
