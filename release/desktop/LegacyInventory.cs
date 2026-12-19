// Local, informational extension to the migration screen only. Never add a
// removal candidate and never inspect the contents of an archive or profile.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;

internal static class LegacyInventory {
    const StringComparison Same = StringComparison.OrdinalIgnoreCase;
    const string Version = @"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}";

    sealed class Limit : Exception { }

    static bool Local(string path) {
        return !String.IsNullOrWhiteSpace(path) && !path.Any(Char.IsControl) &&
               Regex.IsMatch(path, @"\A[A-Za-z]:\\[^:]+\z") && path == Path.GetFullPath(path);
    }

    static bool Uncertain(Exception e) {
        return e is IOException || e is UnauthorizedAccessException || e is ArgumentException ||
               e is NotSupportedException || e is System.Security.SecurityException;
    }

    sealed class Preview {
        readonly UninstallPlan plan;
        readonly Stopwatch watch = new Stopwatch();
        readonly HashSet<string> listed = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        readonly StringBuilder lines = new StringBuilder();
        string projectPrefix;
        int visits;
        bool partial;

        internal Preview(UninstallPlan owner) { plan = owner; }

        void Tick() {
            if (++visits > 256 || watch.ElapsedMilliseconds > 1200 || listed.Count >= 20)
                throw new Limit();
        }

        void Add(string path, string basis) {
            Tick();
            if (listed.Add(path)) lines.AppendLine(basis+"    "+path);
        }

        bool Project(string path) {
            return projectPrefix!=null && (path+"\\").StartsWith(projectPrefix, Same);
        }

        void Folder(string path, Action<string> inspect) {
            Tick();
            if (Project(path)) { partial=true; return; }
            try {
                UninstallInventory.Visit(path, inspect);
            } catch (Exception e) {
                if (!Uncertain(e)) throw;
                Add(path,"未核实 · 目录含链接、已变化或不可访问");
            }
        }

        void Named(string folder, string pattern, string grammar, Action<string> inspect) {
            foreach (string path in Directory.EnumerateFileSystemEntries(folder, pattern)) {
                Tick();
                if (Regex.IsMatch(Path.GetFileName(path), @"\A(?:"+grammar+@")\z",
                    RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)) inspect(path);
            }
        }

        // No File.Open, archive expansion, credential parsing or script execution.
        // Links and unrecognized entries never contribute even a logical size.
        long? Length(string path) {
            Tick();
            if (Project(path)) { partial=true; return null; }
            try {
                return UninstallInventory.MetadataLength(path);
            } catch (Exception e) {
                if (!Uncertain(e)) throw;
                Add(path,"未核实 · 文件含链接、附加数据或不可访问");
                return null;
            }
        }

        bool Artifact(string path, string label) {
            long? length=Length(path);
            if (length.HasValue) Add(path,label+" · "+MaintenanceReport.Size(length.Value));
            return length.HasValue;
        }

        void Application(string root) {
            var owned=new HashSet<string>(plan.Files.Where(f => f.Group=="app" &&
                String.Equals(f.Root,root,Same)).Select(f => f.Name), StringComparer.OrdinalIgnoreCase);
            Action<string> review = path => {
                if (!owned.Contains(Path.GetFileName(path)))
                    Artifact(path,"归属不明 · 安装包名称匹配，当前清单未确认");
            };
            Named(root,"sciauto-*","sciauto-"+Version+@"-(?:py3-none-any\.whl|windows-x64-(?:offline|light)\.exe)",review);
            Named(root,"python-*","python-"+Version+@"-amd64\.zip",review);
            if (plan.PreservedCount>0)
                Add(root,"已知 · 当前安装中有 "+plan.PreservedCount+" 个变更文件，升级前核对原件");
        }

        void EnvironmentFolder(string path) {
            if (listed.Contains(path)) return;
            Folder(path, dir => {
                bool venv = Length(Path.Combine(dir,"pyvenv.cfg")).HasValue;
                Add(dir,venv ? "归属不明 · 有 pyvenv.cfg，未确认退役" : "未核实 · 环境目录缺少可确认的标识");
            });
        }

        void Recovered(string path) {
            if (listed.Any(name => name.StartsWith(path+"\\", Same))) return;
            if (plan.Options!=null && plan.Options.Any(o => o.Deep && o.Id.StartsWith("venv-",StringComparison.Ordinal) &&
                !String.IsNullOrEmpty(o.Path) && o.Path.StartsWith(path+"\\",Same))) return;
            Folder(path, dir => Add(dir,"归属不明 · 重建目录未列为可清理环境"));
        }

        void State(string state) {
            string profile=Path.Combine(state,"setup-profile.json");
            if (Length(profile).HasValue) Add(profile,plan.Profile!=null ?
                "当前配置 · 工作台设置文件" : "未核实 · 配置文件不可用");
            string active=plan.ActiveEnvironment;
            if (!String.IsNullOrEmpty(active)) {
                if (Local(active)) Add(active,"当前配置引用 · Python 环境，未判断进程状态");
                else partial=true;
            }
            Named(state,"setup-profile.*",@"setup-profile\.(?:json\.(?:old|bak|previous)|(?:old|previous)\.json)",
                path => Artifact(path,"归属不明 · 疑似旧配置副本"));
            Named(state,"compose.active.json.*",@"compose\.active\.json\.[a-f0-9]{32}\.bak",
                path => Artifact(path,"已知 · 容器配置替换时的备份位置"));
            Named(state,"reinstall-python.withdrawn-*",@"reinstall-python\.withdrawn-[0-9a-f]{32}\.json",
                path => Artifact(path,"已知 · 已撤销的重建请求"));
            foreach (string name in new[]{"rollback","runtimes"}) {
                string label=name=="rollback" ? "回滚资料" : "专用解释器";
                Folder(Path.Combine(state,name), dir => Add(dir,"已知 · "+label+"位置，可能仍有依赖"));
            }
            Named(state,"python-recovered-*",@"python-recovered-[a-z0-9_]{8}",Recovered);
        }

        void Backups(string folder) {
            int found=listed.Count;
            Named(folder,"pre-r*",@"pre-r[0-9]{1,4}(?:-[0-9_-]{4,32})?", path => Folder(path, dir => {
                string data=Path.Combine(dir,"memory-pg0.tar");
                if (!Artifact(data,"已知 · 历史记忆库备份路径，内容未核实") && !listed.Contains(data))
                    Add(dir,"归属不明 · 疑似升级前备份目录");
            }));
            if (found==listed.Count) Add(folder,"归属不明 · 备份目录，内容未核实");
        }

        void Scan() {
            if (!Local(plan.Root) || !Local(plan.State)) { partial=true; return; }
            if (!String.IsNullOrWhiteSpace(plan.Projects) && Path.IsPathRooted(plan.Projects)) {
                if (!Regex.IsMatch(plan.Projects, @"\A[A-Za-z]:[\\/]")) { partial=true; return; }
                projectPrefix=Path.GetFullPath(plan.Projects).TrimEnd('\\')+"\\";
            }
            // Bound file-system work, excluding the first CLR/JIT path and regex initialization.
            watch.Start();
            UninstallPlan.CheckDirectory(plan.Root);
            if (plan.Maintenance!=null || plan.Files.Any(f=>f.Group=="app" && String.Equals(f.Root,plan.Root,Same)))
                Folder(plan.Root, Application);
            else lines.AppendLine("未核实 · 当前安装清单不可用，已跳过程序目录。");
            if (!plan.StandardState) {
                lines.AppendLine("自定义状态目录未检查，请核对该版本的原配置和独立备份。");
                return;
            }
            string storage=Path.GetDirectoryName(plan.State);
            if (!String.Equals(Path.GetFileName(plan.State),"state",Same) ||
                !String.Equals(Path.GetFileName(storage),"SCIAuto",Same)) { partial=true; return; }
            UninstallPlan.CheckDirectory(storage);
            Folder(storage, root => {
                Folder(plan.State, State);
                Folder(Path.Combine(root,"backups"), Backups);
                EnvironmentFolder(Path.Combine(root,"venv"));
                Named(root,"venv-*","venv-[0-9a-f]{16}",EnvironmentFolder);
                Folder(Path.Combine(root,"tools"), tools => Folder(Path.Combine(tools,"TinyTeX"),
                    dir => Add(dir,"已知 · 共享排版工具位置，可能仍在用")));
            });
        }

        internal string Describe() {
            try { Scan(); }
            catch (Exception e) {
                if (!(e is Limit) && !Uncertain(e)) throw;
                partial=true;
            }
            if (partial) lines.AppendLine("未全部核实 · 检查已达上限、位置不明确或涉及项目目录，请保留原件。");
            if (lines.Length==0) lines.AppendLine("固定位置未发现可识别的历史标记，其他位置未检查。");
            return "旧版与共享资料 · 只读，保留原件，不计入可清理空间"+Environment.NewLine+
                lines+"请到 Windows「已安装的应用」核对旧版登记。仅凭文件名不能确认 MSI 归属。"+
                "切换环境前，请在「重新配置环境」中核对解释器和项目位置。"+Environment.NewLine;
        }
    }

    internal static string Summary(UninstallPlan plan) {
        return new Preview(plan).Describe();
    }
}
