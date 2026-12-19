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
    const string Failed = "未能核实迁移结果。请保留原件，检查安装包、访问权限与可用空间，再核对独立回执。";
    static readonly Dictionary<string, string> Success = new Dictionary<string, string> {
        { "inspect", "工程已通过离线检查。" },
        { "backup", "备份完成，已复核快照、原件与独立回执。" },
        { "verify", "快照与独立回执校验通过。" },
        { "restore", "已恢复到新工程，已重新绑定工程身份与授权。" },
        { "export", "已生成并核验交接包，请分开保管明文内容和可信回执。" },
        { "check-transfer", "交接包与独立回执校验通过。" },
        { "import", "已接收并复核新工程，使用当前账户的授权。" }
    };

    // Only a fixed status or a verified count crosses the boundary. In
    // particular, exceptions, payload names and private IDs stay in the child.
    const string Program = @"
import json,re,sys
wheel,op,source,target,receipt=json.loads(sys.stdin.buffer.read().decode('utf8'))
sys.path.insert(0,wheel)

def stop(code):
    print(code)
    raise SystemExit(2)

def counts(row):
    stats=tuple(row[k] for k in ('fileCount','chatCount','messageCount'))
    if (row['ok'] is not True or not re.fullmatch('[0-9a-f]{32}',row['projectId'])
            or not re.fullmatch('[0-9a-f]{64}',row['sha256'])
            or not all(type(n) is int and n>=0 for n in stats)):
        stop('result')
    return stats

def transfer():
    stage='module'
    try:
        from workbench import project_transfer as handoff
        if getattr(handoff.__loader__,'archive',None)!=wheel:
            stop(stage)
        if op=='export':
            stage='transfer-source'
            original=handoff.inspect(source,offline=True)
            stats=counts(original)
            stage='export'
            written=handoff.export_project(source,target,original['projectId'],receipt=receipt,offline=True,
                                           confirm=True,expected_sha256=original['sha256'])
            stage='exported'
            verified=handoff.verify(target,receipt=receipt)
            for row in (written,verified):
                if (counts(row)!=stats or row['projectId']!=original['projectId']
                        or row['sha256']!=original['sha256']):
                    stop(stage)
            return stats
        stage='check-transfer'
        verified=handoff.verify(source,receipt=receipt)
        stats=counts(verified)
        if op=='import':
            stage='import'
            new=handoff.import_project(source,target,verified['projectId'],receipt=receipt,offline=True,
                                       confirm=True,expected_sha256=verified['sha256'])
            stage='imported'
            local=handoff.inspect(target,offline=True)
            if (counts(new)!=stats or counts(local)!=stats or local['projectId']!=new['projectId']
                    or new['projectId']==verified['projectId'] or new['sourceProjectId']!=verified['projectId']
                    or new['sha256']!=verified['sha256']):
                stop(stage)
        return stats
    except ValueError as exc:
        if stage in ('transfer-source','export','check-transfer','import'):
            reasons={'binary':('UTF-8',),'private':('凭据',),'instructions':('指令',),
                     'unsupported':('普通问答','复杂','不支持的表','会话表结构'),
                     'blind':('盲',),'active':('活动',),'owner':('单一所有者',),
                     'digest':('摘要',),'receipt':('回执',),'exists':('已存在',),
                     'large':('16 MiB',)}
            for code,words in reasons.items():
                if any(word in str(exc) for word in words):
                    if stage=='export' and code=='exists':
                        stop('export')
                    stop(code)
        stop(stage)
    except Exception:
        stop(stage)

if op in ('export','check-transfer','import'):
    print('OK',*transfer())
    raise SystemExit(0)

from workbench import project_recovery as recovery
if getattr(recovery.__loader__,'archive',None)!=wheel:
    raise SystemExit(3)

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

    static bool IsTransfer(string op) {
        return op == "export" || op == "check-transfer" || op == "import";
    }

    static bool NeedsTarget(string op) {
        return op == "backup" || op == "restore" || op == "export" || op == "import";
    }

    static void Inputs(string op, string source, string target, string receipt) {
        if (op == null || !Success.ContainsKey(op)) throw new Problem("请选择支持的工程迁移操作。");
        PathCheck(source);
        UninstallPlan.CheckDirectory(source);
        if (!Directory.Exists(source)) throw new Problem(op == "check-transfer" || op == "import"
            ? "请选择已存在的交接包目录。" : "请选择已存在的原工程或快照目录。");
        if (op == "inspect") return;
        if (String.IsNullOrWhiteSpace(receipt)) throw new Problem("请指定独立回执文件。");
        PathCheck(receipt);
        if (NeedsTarget(op)) {
            PathCheck(target);
            if (File.Exists(target) || Directory.Exists(target) || !Directory.Exists(Path.GetDirectoryName(target)))
                throw new Problem("请选择现有目录下尚不存在的新目标目录，原件不会被覆盖。");
        }
        bool creating = op == "backup" || op == "export";
        if (creating && (File.Exists(receipt) || Directory.Exists(receipt) ||
            !Directory.Exists(Path.GetDirectoryName(receipt))))
            throw new Problem("请在独立的现有目录中指定新的回执文件。");
        if (!creating && !File.Exists(receipt)) throw new Problem("请选择独立保管的可信回执文件。");
        if (String.Equals(Path.GetDirectoryName(receipt), Path.GetDirectoryName(creating ? target : source),
                          StringComparison.OrdinalIgnoreCase))
            throw new Problem(IsTransfer(op) ? "请将回执文件保存在交接包所在目录之外。" : "请将回执文件保存在快照所在目录之外。");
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
                    case "module": throw new Problem("未能加载交接组件，请使用支持工程交接的同版离线安装包修复。");
                    case "transfer-source": throw new Problem("原工程未通过交接检查。请核对当前账户、单一所有者及工程完整性。");
                    case "active": throw new Problem("原工程仍有活动记录。请等待任务结束，停止服务后再交接。");
                    case "owner": throw new Problem("交接仅支持由当前账户单独拥有的工程，请核对所有者和共享授权。");
                    case "binary": throw new Problem("交接包仅支持可核验的 UTF-8 普通文本、源码与表格。请另行处理二进制文件。");
                    case "private": throw new Problem("交接内容可能含凭据或受限文件，已停止。请保留原件并检查要共享的内容。");
                    case "instructions": throw new Problem("交接包不能包含工程指令、技能或自动执行配置。请保留原件并检查要共享的内容。");
                    case "blind": throw new Problem("检测到盲法数据或受保护记录，已停止交接。请遵循原工程的数据管理要求。");
                    case "unsupported": throw new Problem("仅支持已完成的普通问答。复杂会话、工作流或其他不支持的记录无法交接。");
                    case "receipt": throw new Problem("交接包的独立回执不可用。请确认保管位置与来源，不能从包内取用回执。");
                    case "digest": throw new Problem("交接包摘要不一致或文件发生变化。请重新检查原件与独立回执。");
                    case "large": throw new Problem("交接包清单和问答合计超过 16 MiB。请保留原件并分批整理交接内容。");
                    case "exists": throw new Problem("目标或回执已存在，请选择尚不存在的新位置。");
                    case "export": throw new Problem("回执可能已写入。请核对交接包和回执两处，重试时均选新路径。核验通过前勿单独使用回执。");
                    case "exported": throw new Problem("交接包复核失败。请核对交接包和回执两处，重试时均选新路径。核验通过前勿交付或单独使用回执。");
                    case "check-transfer": throw new Problem("交接包未通过校验。请核对独立可信回执和包内容，冷备快照不能作为交接包。");
                    case "import": throw new Problem("接收未完成。请保留交接包，核对新工程目录、写入权限和可用空间。");
                    case "imported": throw new Problem("新工程已写入，但复核未通过。请保留交接包，核对新工程后再使用。");
                }
            }
            if (IsTransfer(op)) {
                if (p.ExitCode != 0 || !Regex.IsMatch(reply, @"\AOK(?: (?:0|[1-9][0-9]{0,8})){3}\z"))
                    throw new Problem(Failed);
                string[] counts = reply.Split(' ');
                return Success[op] + counts[1] + " 个用户文件、" + counts[2] + " 个会话、" + counts[3] + " 条消息。";
            }
            if (p.ExitCode != 0 || !Regex.IsMatch(reply, @"\AOK [1-9][0-9]{0,8}\z")) throw new Problem(Failed);
            return Success[op] + "共 " + reply.Substring(3) + " 个文件。";
        }
    }

    internal static string Run(UninstallPlan plan, string operation, string source, string target, string receipt) {
        try {
            source = (source ?? "").Replace('/','\\').TrimEnd('\\');
            target = NeedsTarget(operation) ? (target ?? "").Replace('/','\\').TrimEnd('\\') : null;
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
