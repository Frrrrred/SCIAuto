using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

// The maintenance host owns the application lock and obtains offline/rebind
// consent. Paths travel over stdin; neither the shell nor user scripts run.
internal static class MigrationBridge {
    sealed class Problem : IOException {
        internal Problem(string text) : base(text) { }
    }

    const string NotReady = "无法验证专用 Python。请使用同版离线安装包配置本机专用 Python，再停止服务并重试。";
    const string Failed = "未能核实迁移结果。请保留原件，检查安装包、访问权限与可用空间，再核对快照和独立回执。";
    static readonly Dictionary<string, string> Success = new Dictionary<string, string> {
        { "inspect", "工程已通过离线检查。" },
        { "backup", "备份完成，已复核快照、原件与独立回执。" },
        { "verify", "快照与独立回执校验通过。" },
        { "restore", "已恢复到新工程，已重新绑定工程身份与授权。" }
    };

    // Only a fixed status or a verified count crosses the boundary. In
    // particular, exceptions, payload names and private IDs stay in the child.
    const string Program = @"
import json,sys
wheel,op,source,target,receipt=json.loads(sys.stdin.buffer.read().decode('utf8'))
sys.path.insert(0,wheel)
from workbench import project_recovery as recovery
if getattr(recovery.__loader__,'archive',None)!=wheel:
    raise SystemExit(3)

def stop(code):
    print(code)
    raise SystemExit(2)

def checked(result):
    if result['ok'] is not True or type(result['fileCount']) is not int or result['fileCount']<1:
        stop('result')
    return result

try:
    if op in ('inspect','backup'):
        stage='source'
        result=checked(recovery.inspect(source,offline=True))
        if op=='backup':
            stage='backup'
            written=checked(recovery.backup(source,target,result['projectId'],offline=True,receipt=receipt))
            stage='written'
            verified=checked(recovery.verify(target,against=source,receipt=receipt))
            if result!=written or written!=verified:
                stop(stage)
    elif op in ('verify','restore'):
        stage='verify'
        result=checked(recovery.verify(source,receipt=receipt))
        if op=='restore':
            stage='restore'
            new=checked(recovery.restore(source,target,result['projectId'],offline=True,rebind=True,receipt=receipt))
            if (new['projectId']==result['projectId'] or new['sourceProjectId']!=result['projectId']
                    or new['sha256']!=result['sha256'] or new['fileCount']!=result['fileCount']):
                stop(stage)
    else:
        stop('result')
except Exception:
    stop(stage)
print('OK',result['fileCount'])
";

    static void PathCheck(string path) {
        if (String.IsNullOrWhiteSpace(path) || !Regex.IsMatch(path, @"\A[A-Za-z]:\\") ||
            path.Substring(3).Split('\\').Any(s => String.IsNullOrEmpty(s) || s.TrimEnd(' ','.') != s ||
                s.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0))
            throw new Problem("请使用本机完整路径，不能包含链接、相对路径或网络共享。");
        UninstallPlan.CheckDirectory(Path.GetDirectoryName(path));
    }

    static void Inputs(string op, string source, string target, string receipt) {
        if (op == null || !Success.ContainsKey(op)) throw new Problem("请选择支持的工程迁移操作。");
        PathCheck(source);
        UninstallPlan.CheckDirectory(source);
        if (!Directory.Exists(source)) throw new Problem("请选择已存在的原工程或快照目录。");
        if (op == "inspect") return;
        PathCheck(receipt);
        if (op != "verify") {
            PathCheck(target);
            if (File.Exists(target) || Directory.Exists(target) || !Directory.Exists(Path.GetDirectoryName(target)))
                throw new Problem("请选择现有目录下尚不存在的新目标目录，原件不会被覆盖。");
        }
        if (op == "backup" && (File.Exists(receipt) || Directory.Exists(receipt) ||
            !Directory.Exists(Path.GetDirectoryName(receipt))))
            throw new Problem("请在独立的现有目录中指定新的回执文件。");
        if (String.Equals(Path.GetDirectoryName(receipt), Path.GetDirectoryName(op == "backup" ? target : source),
                          StringComparison.OrdinalIgnoreCase))
            throw new Problem("请将回执文件保存在快照所在目录之外。");
    }

    // Keep the checked handles open without write/delete sharing until the
    // worker exits. Never trust a Python path from the editable setup profile.
    sealed class Pinned : IDisposable {
        readonly List<FileStream> held = new List<FileStream>();
        internal FileStream Open(string path, string digest) {
            var input = File.OpenRead(path);
            held.Add(input);
            if (!UninstallInventory.SingleFile(input) || !Setup.MatchesInstalledBinary(input,digest))
                throw new Problem("应用或运行环境文件已变化，请使用同版离线包修复后重试。");
            input.Position = 0;
            return input;
        }
        public void Dispose() { foreach (var file in held) file.Dispose(); }
    }

    static RemovalFile Installed(UninstallPlan plan, string pattern, string missing) {
        var match = plan.Files.Where(f => f.Group == "app" && f.Root == plan.Root &&
            Regex.IsMatch(f.Name,pattern,RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)).ToArray();
        if (match.Length != 1) throw new Problem(missing);
        return match[0];
    }

    static bool IsCode(string path) {
        return Regex.IsMatch(path, @"\.(exe|dll|pyd|py|pyc|zip|_pth|local)$|\\pyvenv\.cfg$",
                             RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    }

    // -S excludes site packages and -B with a non-directory cache prefix
    // prevents normal __pycache__ output from becoming an import source.
    static IEnumerable<string> RuntimeFiles(string root, string sub) {
        string folder = sub == "" ? root : UserInstall.SafePath(root,sub);
        foreach (var path in Directory.EnumerateFiles(folder))
            if (IsCode(path)) yield return path.Substring(root.Length + 1);
        foreach (var dir in Directory.EnumerateDirectories(folder)) {
            string name = Path.GetFileName(dir);
            if (sub == "" && name != "DLLs" && name != "Lib") continue;
            if (name == "__pycache__" || (sub == "Lib" && name == "site-packages")) continue;
            foreach (var file in RuntimeFiles(root, Path.Combine(sub,name))) yield return file;
        }
    }

    static string Python(UninstallPlan plan, Pinned files) {
        var zip = Installed(plan, @"\A" + Regex.Escape(ManagedPython.ArchiveName) + @"\z", NotReady);
        using (var stream = typeof(ManagedPython).Assembly.GetManifestResourceStream("SCIAuto.Python"))
        using (var reader = new StreamReader(stream)) {
            var pin = new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(reader.ReadToEnd());
            if (!zip.Matches((string)pin["sha256"])) throw new Problem(NotReady);
        }
        string python = ManagedPython.Executable(plan.State);
        if (!ManagedPython.Ready(python)) throw new Problem(NotReady);
        string root = Path.GetDirectoryName(python);
        UninstallPlan.CheckDirectory(root);
        if (File.Exists(Path.Combine(Path.GetDirectoryName(root),"pyvenv.cfg"))) throw new Problem(NotReady);
        using (var archive = new ZipArchive(files.Open(zip.FullName,zip.Digest),ZipArchiveMode.Read,true))
        using (var sha = SHA256.Create()) {
            var code = archive.Entries.Where(e => IsCode(e.FullName) &&
                (!e.FullName.Contains("/") || e.FullName.StartsWith("DLLs/") ||
                (e.FullName.StartsWith("Lib/") && !e.FullName.StartsWith("Lib/site-packages/"))))
                .ToDictionary(e => e.FullName.Replace('/','\\'), StringComparer.OrdinalIgnoreCase);
            foreach (string name in RuntimeFiles(root,"")) {
                ZipArchiveEntry entry;
                if (!code.TryGetValue(name,out entry)) throw new Problem(NotReady);
                using (var input = entry.Open())
                    files.Open(UserInstall.SafePath(root,name),BitConverter.ToString(sha.ComputeHash(input)).Replace("-",""));
                code.Remove(name);
            }
            if (code.Count != 0) throw new Problem(NotReady);
        }
        return python;
    }

    static string Worker(string python, string op, string[] data) {
        var info = new ProcessStartInfo(python, "-IBS -X utf8 -X pycache_prefix=python.exe -c \"" + Program + "\"") {
            WorkingDirectory = Path.GetDirectoryName(python), UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        };
        info.EnvironmentVariables.Clear();
        info.EnvironmentVariables["SystemRoot"] = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        info.EnvironmentVariables["PATH"] = Environment.SystemDirectory;
        byte[] request = new UTF8Encoding(false,true).GetBytes(new JavaScriptSerializer().Serialize(data));
        using (var p = Process.Start(info)) {
            var errors = p.StandardError.ReadToEndAsync();
            var output = p.StandardOutput.ReadToEndAsync();
            p.StandardInput.BaseStream.Write(request,0,request.Length);
            p.StandardInput.Close();
            p.WaitForExit();
            string reply = output.GetAwaiter().GetResult().TrimEnd('\r','\n');
            if (errors.GetAwaiter().GetResult().Length != 0) throw new Problem(Failed);
            if (p.ExitCode == 2) {
                switch (reply) {
                    case "source": throw new Problem("工程未通过离线检查。请关闭应用与任务，核对当前账户、单一所有者及工程完整性。");
                    case "backup": throw new Problem("备份未完成。请核对新目标、独立回执路径和可用空间，并保留原件。");
                    case "written": throw new Problem("已写入备份，但与原件或回执复核不一致。请保留原件，勿使用此次备份。");
                    case "verify": throw new Problem("快照未通过校验。请核对独立回执、文件完整性与所有者。");
                    case "restore": throw new Problem("恢复未通过检查。请保留原快照，检查新工程目录、访问权限和可用空间。");
                }
            }
            if (p.ExitCode != 0 || !Regex.IsMatch(reply, @"\AOK [1-9][0-9]{0,8}\z")) throw new Problem(Failed);
            return Success[op] + "共 " + reply.Substring(3) + " 个文件。";
        }
    }

    internal static string Run(UninstallPlan plan, string operation, string source, string target, string receipt) {
        try {
            source = (source ?? "").Replace('/','\\').TrimEnd('\\');
            target = operation == "backup" || operation == "restore"
                ? (target ?? "").Replace('/','\\').TrimEnd('\\') : null;
            receipt = operation != "inspect" ? (receipt ?? "").Replace('/','\\') : null;
            Inputs(operation,source,target,receipt);
            UninstallPlan.CheckDirectory(plan.Root);
            UninstallPlan.CheckDirectory(plan.State);
            var wheel = Installed(plan, @"\Asciauto-[a-z0-9_.+-]+\.whl\z", "无法确认唯一的已安装应用包，请使用同版离线包修复。");
            using (var files = new Pinned()) {
                files.Open(wheel.FullName,wheel.Digest);
                string python = Python(plan,files);
                return Worker(python,operation,new[] {wheel.FullName,operation,source,target,receipt});
            }
        } catch (Problem) { throw; }
        catch (Exception) { throw new IOException(Failed); }
    }
}
