using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

// Only the native confirmation window can prepare a request. No browser-supplied fields.
internal sealed class LoopbackRequest {
    public string action, kind, program, scope, started, sid, ticket;
    public string name { get; set; }
    public int port, pid, recordedPort;
    internal LoopbackEndpoint original;
    internal LoopbackEndpoint Endpoint() {
        return original ?? new LoopbackEndpoint { Kind = kind, Program = program, Port = port, Pid = pid,
                                      Started = Int64.Parse(started, CultureInfo.InvariantCulture) };
    }
    internal string Label {
        get {
            if (kind == "docker") {
                if (original == null) return "Docker 本机端口";
                if (original.IsMemory) return original.MemoryPort == 8888 ? "记忆 API" : "记忆控制台";
                return "Docker 工作台";
            }
            return kind == "cc" ? "CC Switch" : kind == "bridge" ? "SCIAuto 配对" : "本地工作台";
        }
    }
    internal string Preview(bool undo) {
        var msg = (undo ? "撤销已保存的入站规则？" : "为这一项添加 Windows 防火墙入站规则？") +
            "\n\n" + Label + "   ·   TCP " + scope + "\n" + program +
            "\n\n来源和目标均限定为 127.0.0.1，适用于所有网络配置文件。\n";
        if (undo) return msg + "撤销可能中断本机连接。不会删除其他程序或手工添加的规则。";
        if (kind == "bridge") msg += "保存这个配对端口供下次启动优先使用。端口被占用时需要重新检测。\n";
        if (kind == "docker") msg += "此规则适用于 Docker 后端。若将来其他容器复用这个端口，也会受到同一规则影响。停用后请撤销。\n";
        return msg + "同机其他进程也能访问此端口，局域网无法通过这条规则访问。" +
            "\n规则将保留至撤销。写入后立即验证，连接失败会尝试自动回退。";
    }
    internal string Fingerprint() {
        using (var hash = SHA256.Create()) {
            var bytes = Encoding.UTF8.GetBytes(sid + "|" + kind + "|" + program.ToUpperInvariant() + "|" + scope);
            return "SCIAuto.Loopback.v1." + BitConverter.ToString(hash.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
        }
    }
}

internal sealed class LoopbackRepair {
    readonly Func<LoopbackEndpoint, bool> owns;
    readonly Func<int, bool> connected;
    readonly Func<LoopbackRequest, int> execute;
    internal LoopbackRepair(Func<LoopbackEndpoint, bool> owns, Func<int, bool> connected,
                            Func<LoopbackRequest, int> execute) {
        this.owns = owns;
        this.connected = connected;
        this.execute = execute;
    }

    internal static LoopbackRequest Plan(LoopbackEndpoint e, string scope = null) {
        if (e == null || e.Port < 1 || e.Port > 65535 || e.Pid <= 0 || e.Started <= 0 ||
            (e.Kind == "bridge" && e.Port < 1024) ||
            (e.Kind == "docker" && (e.Port < 1024 || String.IsNullOrEmpty(e.ContainerId))) ||
            (e.Kind != "cc" && e.Kind != "bridge" && e.Kind != "local" && e.Kind != "docker")) return null;
        var port = e.Port.ToString(CultureInfo.InvariantCulture);
        if (scope != null && scope != port) return null;
        return new LoopbackRequest { original = e, program = e.Program, kind = e.Kind, scope = port, recordedPort = e.RecordedBridgePort,
            port = e.Port, pid = e.Pid, started = e.Started.ToString(CultureInfo.InvariantCulture) };
    }

    internal int Apply(LoopbackRequest r, Func<string, bool> confirm) {
        var endpoint = r.Endpoint();
        if (!owns(endpoint)) return 11;
        if (connected(r.port)) return 10;
        if (!confirm(r.Preview(false))) return 17;
        if (!owns(endpoint)) return 11;
        if (connected(r.port)) return 10;
        r.action = "apply";
        int result = execute(r);
        if (result == 10 && (!owns(endpoint) || !connected(r.port))) return 20;
        return result;
    }

    internal int Remove(LoopbackRequest r, Func<string, bool> confirm) {
        if (!confirm(r.Preview(true))) return 17;
        r.action = "remove";
        return execute(r);
    }

    internal static string Result(int code, bool undo) {
        switch (code) {
            case 0: return undo ? "已撤销所选规则并确认移除。" : "已核对规则和进程，TCP 连接通过。请重试原操作。";
            case 10: return "连接已恢复，没有添加规则。";
            case 11: return "进程或监听端口已变化，请重新检测。";
            case 12: return "同名规则已存在，没有重复放行。请检查组织策略或其他网络过滤软件。";
            case 13: return "验证未通过，已自动撤销本次新增规则。请检查组织策略或其他网络过滤软件。";
            case 14: return "无法确认回退结果。请检查下方规则及 Windows 防火墙中的 SCIAuto.Loopback.v1 组。";
            case 15: return "身份、规则或范围不匹配，已拒绝操作。请用同一 Windows 帐户确认。";
            case 17: return "已取消，没有改动防火墙。";
            case 18: return "规则已验证，但无法保存配对端口。下次启动请重新检测，或撤销此规则。";
            case 19: return "规则已移除，配对端口偏好未能清除。";
            case 20: return "管理员进程能连接，但桌面进程尚未连通。未新增规则，请检查程序级过滤设置。";
            default: return "未能核实操作结果。请重新检测，并检查 Windows 防火墙服务、权限和本机策略。";
        }
    }
}

internal static class LoopbackPolicy {
    internal static string Command(LoopbackRequest request) {
        using (var identity = WindowsIdentity.GetCurrent()) request.sid = identity.User.Value;
        var data = Convert.ToBase64String(Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(request)));
        var code = "$ErrorActionPreference='Stop';$ProgressPreference='SilentlyContinue';" +
            "$env:PSModulePath=[IO.Path]::Combine([Environment]::SystemDirectory,'WindowsPowerShell\\v1.0\\Modules');" +
            "$request=ConvertFrom-Json -InputObject ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + data + "')));\n";
        using (var script = typeof(LoopbackPolicy).Assembly.GetManifestResourceStream("SCIAuto.Loopback.ps1"))
        using (var reader = new StreamReader(script)) code += reader.ReadToEnd();
        var args = "-NoLogo -NoProfile -NonInteractive -EncodedCommand " + Convert.ToBase64String(Encoding.Unicode.GetBytes(code));
        if (args.Length > 31000) throw new InvalidOperationException();
        return args;
    }

    static Process Start(LoopbackRequest request, bool elevate) {
        var info = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
                                        Command(request)) {
            WorkingDirectory = Environment.SystemDirectory, UseShellExecute = elevate,
            RedirectStandardOutput = !elevate, RedirectStandardError = !elevate,
            CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden
        };
        if (elevate) info.Verb = "runas";
        return Process.Start(info);
    }

    internal static List<LoopbackRequest> List() {
        using (var p = Start(new LoopbackRequest { action = "list" }, false)) {
            var output = p.StandardOutput.ReadToEndAsync();
            p.BeginErrorReadLine();
            if (!p.WaitForExit(30000) || p.ExitCode != 0) throw new InvalidOperationException();
            var list = new List<LoopbackRequest>();
            foreach (var row in output.Result.Split(new[] {'\r', '\n'}, StringSplitOptions.RemoveEmptyEntries))
                list.Add(new JavaScriptSerializer().Deserialize<LoopbackRequest>(
                    Encoding.UTF8.GetString(Convert.FromBase64String(row))));
            return list;
        }
    }

    internal static int Execute(LoopbackRequest r) {
        try {
            if (r.action == "remove") {
                using (var child = Start(r, true)) return child.WaitForExit(90000) ? child.ExitCode : 14;
            }
            if (r.action != "apply") return 15;
            r.ticket = Guid.NewGuid().ToString("N");
            var id = @"Local\SCIAuto.Loopback." + r.ticket;
            using (var ready = new EventWaitHandle(false, EventResetMode.AutoReset, id))
            using (var verified = new EventWaitHandle(false, EventResetMode.AutoReset, id + ".ok"))
            using (var p = Start(r, true)) {
                var timer = Stopwatch.StartNew();
                var endpoint = r.Endpoint();
                bool accepted = false;
                while (!p.WaitForExit(100)) {
                    if (timer.ElapsedMilliseconds > 90000) return 14;
                    if (ready.WaitOne(0) && LoopbackProbe.StillOwns(endpoint) &&
                        LoopbackProbe.Connect(r.port) && (r.kind != "docker" || LoopbackDocker.ServiceReady(endpoint)) &&
                        LoopbackProbe.StillOwns(endpoint))
                        accepted = verified.Set();
                }
                return p.ExitCode == 0 && !accepted ? 14 : p.ExitCode;
            }
        } catch (Win32Exception error) { return error.NativeErrorCode == 1223 ? 17 : 16; }
    }
}
