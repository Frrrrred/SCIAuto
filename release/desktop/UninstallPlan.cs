using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.NetworkInformation;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

// Only the embedded installation index can own application files. A profile
// supplies display text and a restart preference, never a deletion target.
internal sealed class UninstallOption {
    internal string Id, Title, Description, Unavailable, Path;
    internal long Bytes;
    internal bool Deep;
    internal long RetainedBytes;
    internal int Count;
}

internal sealed class UninstallPlan {
    internal string Root, State, Projects, Summary, Protection;
    internal string ActiveEnvironment;
    internal long ApplicationBytes;
    internal int ApplicationCount, PreservedCount;
    internal int RemovedCount;
    internal long RemovedBytes;
    internal Action<System.Windows.Forms.IWin32Window> Tools;
    internal UninstallOption[] Options;
    internal string[] Preserved;
    internal readonly List<string> Leftovers = new List<string>();
    internal readonly List<string> RetiredFolders = new List<string>();
    internal readonly List<RemovalFile> Files = new List<RemovalFile>();
    internal RemovalFile Profile, Maintenance;
    internal string Marker { get { return UserInstall.SafePath(State, "reinstall-python.json"); } }
    int port;
    bool python, standardState;
    internal bool StandardState { get { return standardState; } }

    internal static void CheckDirectory(string path) {
        if (String.IsNullOrWhiteSpace(path) || path.StartsWith(@"\\") || !Path.IsPathRooted(path) ||
            !String.Equals(path,Path.GetFullPath(path),StringComparison.OrdinalIgnoreCase))
            throw new IOException("无法确认本机目录，请检查安装路径和状态目录。");
        var ancestors = new Stack<DirectoryInfo>();
        for (var dir = new DirectoryInfo(path); dir != null; dir = dir.Parent) ancestors.Push(dir);
        foreach (var dir in ancestors) {
            try {
                var flags = File.GetAttributes(dir.FullName);
                if ((flags & (FileAttributes.ReparsePoint | FileAttributes.Directory)) != FileAttributes.Directory)
                    throw new IOException("目录含链接或异常文件，已停止操作。请检查 " + dir.FullName);
            } catch (FileNotFoundException) { return; }
              catch (DirectoryNotFoundException) { return; }
        }
    }

    internal static UninstallPlan ForMaintenance(string root, string state, bool standard) {
        CheckDirectory(root);
        CheckDirectory(state);
        var plan = new UninstallPlan {
            Root=root, State=state, standardState=standard, Projects="未读取到工程库路径，所有工程均保留",
            Summary="移除当前用户的应用、安装登记及匹配的快捷方式。",
            Protection="保留科研项目、会话、配置、凭据、备份、当前环境、Docker 镜像和数据卷。"
        };
        plan.ReadProfile();
        plan.CheckPort();
        return plan;
    }

    internal static UninstallPlan Inspect(string root, string state, string[] index, bool standard) {
        var plan=ForMaintenance(root,state,standard);
        plan.ScanApplication(index);
        plan.ScanOptions(standard);
        return plan;
    }

    void ReadProfile() {
        string name = "setup-profile.json";
        string path = UserInstall.SafePath(State,name);
        if (!File.Exists(path)) return;
        try {
            using (var file = File.OpenRead(path)) {
                if (file.Length > 1048576 || !UninstallInventory.SingleFile(file)) return;
                Profile = new RemovalFile(State,name,"profile",file);
                file.Position = 0;
                using (var reader = new StreamReader(file))
                    ReadSettings(new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(reader.ReadToEnd()));
            }
        } catch (ArgumentException) { python=false; }
          catch (InvalidOperationException) { python=false; }
    }

    void ReadSettings(Dictionary<string,object> settings) {
        object value;
        if (settings == null) return;
        if (settings.TryGetValue("venvDir",out value)) ActiveEnvironment=value as string;
        if (settings.TryGetValue("port",out value) && value is int) port = (int)value;
        if (!settings.TryGetValue("projectsDir",out value) || !(value is string)) return;
        string folder = (string)value;
        if (String.IsNullOrWhiteSpace(folder) || folder.Any(Char.IsControl) || !Path.IsPathRooted(folder)) return;
        Projects = folder;
        python = settings.TryGetValue("mode",out value) && "local-python".Equals(value) &&
                 ValidField(settings,"version",@"[0-9]+\.[0-9]+\.[0-9]+") &&
                 ValidField(settings,"applicationCommit","[0-9a-f]{40}") &&
                 ValidField(settings,"wheelSHA256","[0-9a-f]{64}") &&
                 SeparateDirectory(settings,"venvDir") && SeparateDirectory(settings,"projectsDir") &&
                 settings.TryGetValue("venvPython",out value) && !String.IsNullOrWhiteSpace(value as string) &&
                 port > 0 && port <= 65535;
    }

    // Keep static eligibility aligned with upgrade_preflight._identity and
    // local_setup._recovery_paths. Live checks still run at configuration time.
    static bool ValidField(Dictionary<string,object> settings,string key,string pattern) {
        object value;
        if (!settings.TryGetValue(key,out value) || !(value is string)) return false;
        string text = (string)value;
        return text.Trim('0').Length>0 && Regex.IsMatch(text,@"\A"+pattern+@"\z");
    }

    bool SeparateDirectory(Dictionary<string,object> settings,string key) {
        object value;
        if (!settings.TryGetValue(key,out value) || !(value is string)) return false;
        string folder = (string)value;
        if (!Regex.IsMatch(folder,@"\A[A-Za-z]:\\") || folder.Any(Char.IsControl) ||
            folder.Split('\\','/').Contains("..")) return false;
        try {
            string parent = Path.GetFullPath(folder).TrimEnd('\\')+"\\";
            return !(State.TrimEnd('\\')+"\\").StartsWith(parent,StringComparison.OrdinalIgnoreCase);
        } catch (IOException) { return false; }
          catch (NotSupportedException) { return false; }
    }

    internal void CheckPort() {
        int alternate;
        Int32.TryParse(Environment.GetEnvironmentVariable("SCIAUTO_WEB_PORT"),out alternate);
        if (port == 0 && alternate == 0) return;
        if (IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners()
                .Any(endpoint => endpoint.Port == port || endpoint.Port == alternate))
            throw new IOException("工作台配置的端口仍在监听。请核对本机服务和任务，停止服务并退出后再试。");
    }

    void ScanApplication(string[] index) {
        var kept = new List<string>();
        var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        Maintenance = RemovalFile.Read(Root,"SCIAutoMaintenance.exe","maintenance");
        foreach (string row in index) {
            if (row.Length <= 66 || row.Substring(64,2)!="  " || !names.Add(row.Substring(66)))
                throw new IOException("应用文件清单无效，请使用同版安装包修复。");
            string name = row.Substring(66);
            string path = UserInstall.SafePath(Root,name);
            if (!File.Exists(path)) continue;
            var item = RemovalFile.Read(Root,name,"app");
            if (!item.Matches(row.Substring(0,64)) || !UserInstall.CanRemove(path)) kept.Add(path);
            else Files.Add(item);
        }
        ApplicationCount=Files.Count;
        ApplicationBytes=Files.Sum(f=>f.Bytes);
        Preserved=kept.ToArray();
        PreservedCount=kept.Count;
    }

    void ScanOptions(bool standard) {
        var rebuild = new UninstallOption {
            Id="rebuild", Title="重装时新建独立 Python 环境", Path=State,
            Description="在 R17 或更新版本中再次确认。保留原项目、端口和旧环境，不复制额外依赖。共用配置的新版便携版也会收到提示。"
        };
        var cache = new UninstallOption {
            Id="cache", Title="清理网页临时缓存", Path=State,
            Description="仅清理可识别的 WebView2 缓存。保留登录信息和站点存储，首次打开可能较慢。"
        };
        var logs = new UninstallOption {
            Id="logs", Title="清理桌面启动日志", Path=Path.Combine(State,"desktop-startup.log"),
            Description="移除已有的启动诊断记录，之后无法用它排查历史问题。保留工作台日志。"
        };
        Options = new[]{rebuild,cache,logs};
        if (!standard) {
            foreach (var option in Options) option.Unavailable="自定义状态目录仅保留，不做更改。";
            return;
        }
        if (!python) rebuild.Unavailable="未发现可用的本机 Python 配置。";
        else if (File.Exists(Marker) || Directory.Exists(Marker)) rebuild.Unavailable="已有待处理的重建请求。";
        ScanOptional(cache);
        ScanOptional(logs);
        MaintenanceScan.Append(this);
    }

    void ScanOptional(UninstallOption option) {
        try {
            var verified = new Dictionary<string,string>(StringComparer.Ordinal);
            var items = UninstallInventory.Collect(State,option.Id,verified.Add)
                .Select(name=>RemovalFile.Read(State,name,option.Id)).ToArray();
            if (items.Any(f=>!f.Matches(verified[f.Name]))) throw new IOException("清理候选文件发生变化。");
            option.Count = items.Length;
            option.Bytes = items.Sum(f=>f.Bytes);
            if (items.Length == 0) option.Unavailable="未找到可安全清理的文件。";
            else Files.AddRange(items);
        } catch (IOException) { option.Unavailable="文件被占用或无法核实，已保留。"; }
          catch (UnauthorizedAccessException) { option.Unavailable="无访问权限，已保留。"; }
    }

    internal void Apply(string[] selected, Action requireIdle, Action unregister) {
        var permitted = Options.Where(o=>String.IsNullOrEmpty(o.Unavailable)).Select(o=>o.Id);
        if (selected.Except(permitted).Any() || selected.Distinct().Count()!=selected.Length)
            throw new IOException("卸载选择无效，请重新查看。");
        RunWhileIdle(requireIdle, () => {
            MaintenanceScan.Verify(this,selected);
            var transaction = new UninstallTransaction(this, selected);
            transaction.Run(() => { requireIdle(); CheckPort(); unregister(); });
            return "";
        });
    }

    internal string RunWhileIdle(Action requireIdle, Func<string> work) {
        return RunUntilStartup(requireIdle,release=>work());
    }

    internal string RunUntilStartup(Action requireIdle, Func<Action,string> work) {
        CheckDirectory(Root);
        CheckDirectory(State);
        using (var gate = ServiceLock()) {
            requireIdle();
            CheckPort();
            if (Profile != null) Profile.Check();
            else if (File.Exists(UserInstall.SafePath(State,"setup-profile.json")))
                throw new IOException("无法确认本地配置或配置已变化，请重新查看。");
            // The verified desktop child owns this same lock during --check.
            return work(()=>{ if (gate!=null) gate.Dispose(); });
        }
    }

    FileStream ServiceLock() {
        if (!Directory.Exists(State)) return null;
        string path = UserInstall.SafePath(State,"local-server.lock");
        if (!standardState && !File.Exists(path)) return null;
        var handle = new FileStream(path,standardState ? FileMode.OpenOrCreate : FileMode.Open,FileAccess.ReadWrite,FileShare.ReadWrite);
        try {
            if (!UninstallInventory.SingleFile(handle)) throw new IOException("无法确认工作台锁文件。");
            handle.Lock(0,1);
            return handle;
        } catch {
            handle.Dispose();
            throw new IOException("工作台正在启动或配置，或无法取得状态锁。请稍后重试。");
        }
    }

    internal string ResultMessage(string[] selected, List<string> leftovers) {
        string message = "已移除应用登记，已清理 " + RemovedCount + " 个文件（" + MaintenanceReport.Size(RemovedBytes) +
            "）。科研项目、用户配置和当前环境已保留。";
        var extra = Options.Where(o=>selected.Contains(o.Id) && o.Count>0).Select(o=>o.Title).ToArray();
        if (extra.Length>0) message += "\n所选清理项　" + String.Join("、",extra);
        if (selected.Contains("rebuild"))
            message += "\n下次配置本机 Python 时，请按提示确认新建独立环境。";
        if (PreservedCount > 0) message += "\n已保留 " + PreservedCount + " 个修改过的文件，重装前请核对 " + Root;
        if (leftovers.Count > 0) message += "\n以下位置仍有文件或未能完成复核，请在退出后检查。\n" +
            String.Join("\n",leftovers.Distinct().Take(5));
        return message;
    }
}

internal sealed class RemovalFile {
    internal readonly string Root, Name, Group, Digest;
    internal readonly long Bytes;
    internal string FullName { get { return UserInstall.SafePath(Root,Name); } }

    internal RemovalFile(string root,string name,string group,FileStream file) {
        Root=root; Name=name; Group=group; Bytes=file.Length;
        using (var sha = SHA256.Create())
            Digest=BitConverter.ToString(sha.ComputeHash(file)).Replace("-","").ToLowerInvariant();
    }

    internal static RemovalFile Read(string root,string name,string group) {
        using (var file = File.OpenRead(UserInstall.SafePath(root,name))) {
            if (!UninstallInventory.SingleFile(file)) throw new IOException("无法确认文件归属，已停止操作。" + name);
            return new RemovalFile(root,name,group,file);
        }
    }

    internal bool Matches(string digest) { return String.Equals(Digest,digest,StringComparison.OrdinalIgnoreCase); }
    internal void Check() { CheckAt(FullName); }
    internal void CheckAt(string path) {
        using (var file = File.OpenRead(path)) {
            if (file.Length != Bytes || !UninstallInventory.SingleFile(file) || !Setup.MatchesInstalledBinary(file,Digest))
                throw new IOException("预览后文件发生变化，已停止卸载。请重新核对 " + Name);
        }
    }
}
