using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

// The desktop and installer resolve the same user, local daemon and restored volumes.
internal static partial class Desktop {
    static string root, stateDir, project;

    static string LocalProject() {
        string sid = WindowsIdentity.GetCurrent().User.Value;
        using (var hash = SHA256.Create())
            return "sciauto-desktop-" + BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(sid)), 0, 6).Replace("-", "").ToLowerInvariant();
    }

    internal static string Quote(string s) {
        var b = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in s) {
            if (c == '\\') { slashes++; continue; }
            b.Append('\\', c == '"' ? 2 * slashes + 1 : slashes);
            slashes = 0;
            b.Append(c);
        }
        return b.Append('\\', 2 * slashes).Append('"').ToString();
    }

    static Dictionary<string, object> ReadJson(string path) {
        var ser = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
        return ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
    }

    static string FindDocker(bool required) {
        string known = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Docker", "Docker", "resources", "bin", "docker.exe");
        if (File.Exists(known)) return known;
        known = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Programs", "DockerDesktop", "resources", "bin", "docker.exe");
        if (File.Exists(known)) return known;
        foreach (string folder in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';')) {
            string d = folder.Trim('"');
            if (!Path.IsPathRooted(d)) continue;
            string exe = Path.Combine(d, "docker.exe");
            if (File.Exists(exe)) return exe;
        }
        if (required) throw new IOException("请先安装并启动使用 Linux 容器的 Docker Desktop，或在配置向导中切换为「本机原生 Python 模式」。");
        return null;
    }

    static bool DockerProbe(string[] args) {
        if (args[0] == "compose") return args.Contains("version") || args.Contains("ps") || args.Contains("exec");
        return args[0] == "info" || args[0] == "ps" || args[0] == "top" || args[0] == "exec" || (args.Length > 1 && args[1] == "inspect");
    }

    static string RunDocker(string dockerBin, string localEndpoint, Dictionary<string, string> volumes, string port, bool optional, Action<string> log, params string[] args) {
        var command = localEndpoint == null ? args : new[] { "--host", localEndpoint }.Concat(args).ToArray();
        var info = new ProcessStartInfo(dockerBin, String.Join(" ", command.Select(Quote))) {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true,
            RedirectStandardError = true, StandardOutputEncoding=Encoding.UTF8, WorkingDirectory = root
        };
        foreach (string key in new[] { "COMPOSE_PROFILES", "SCIAUTO_PROJECTS_VOLUME", "SCIAUTO_VAULT_VOLUME", "SCIAUTO_CREDENTIALS_VOLUME", "SCIAUTO_IPC_VOLUME" })
            info.EnvironmentVariables.Remove(key);
        if (localEndpoint != null)
            foreach (string k in new[] { "DOCKER_CONTEXT", "DOCKER_HOST", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH",
                                          "BUILDX_BUILDER", "BUILDKIT_HOST" })
                info.EnvironmentVariables.Remove(k);
        if (volumes != null) foreach (var pair in volumes) info.EnvironmentVariables[pair.Key] = pair.Value;
        if (!String.IsNullOrEmpty(port)) info.EnvironmentVariables["SCIAUTO_WEB_PORT"] = port;

        using (var p = Process.Start(info)) {
            var outBuilder = new StringBuilder();
            var errBuilder = new StringBuilder();
            p.OutputDataReceived += (s, e) => { if (e.Data != null) { outBuilder.AppendLine(e.Data); if (log != null) log(e.Data); } };
            p.ErrorDataReceived += (s, e) => { if (e.Data != null) { errBuilder.AppendLine(e.Data); if (log != null) log(e.Data); } };
            p.BeginOutputReadLine();
            p.BeginErrorReadLine();
            // A stalled inspect is not a missing image. Never start a rebuild on a timeout.
            if (DockerProbe(args) && !p.WaitForExit(args[0]=="exec" ? 30000 : 10000)) {
                try { p.Kill(); } catch (InvalidOperationException) { }
                throw new IOException("Docker 检查超时。请打开 Docker Desktop，检查 WSL 2 状态，等引擎启动后重试。");
            }
            p.WaitForExit();
            if (p.ExitCode != 0) {
                if (optional) return "";
                throw new IOException("Docker " + args[0] + " 失败: " + errBuilder.ToString().Trim());
            }
            return outBuilder.ToString().Trim();
        }
    }

    static string VerifyLocalDockerEngine(string dockerBin) {
        string endpoint = Environment.GetEnvironmentVariable("DOCKER_HOST");
        string context = Environment.GetEnvironmentVariable("DOCKER_CONTEXT");
        if (!String.IsNullOrEmpty(context))
            endpoint = RunDocker(dockerBin, null, null, null, false, null, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}", "--", context);
        else if (String.IsNullOrEmpty(endpoint))
            endpoint = RunDocker(dockerBin, null, null, null, false, null, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}");
        if (!Regex.IsMatch(endpoint, @"\Anpipe:////\./pipe/[A-Za-z0-9_.-]+\z", RegexOptions.IgnoreCase))
            throw new IOException("SCIAuto 需要本机 Docker 引擎 (Named Pipe)。");
        string engine = RunDocker(dockerBin, endpoint, null, null, false, null, "info", "--format", "{{.OSType}}/{{.Architecture}}");
        if (engine != "linux/x86_64" && engine != "linux/amd64")
            throw new IOException("请切换到本机 x64 Linux 容器引擎。");
        RunDocker(dockerBin, endpoint, null, null, false, null, "compose", "version");
        return endpoint;
    }

    static Dictionary<string, string> ReadVolumeBindings(string dockerBin, string localEndpoint) {
        var volumes = new Dictionary<string, string>();
        string bindings = Path.Combine(stateDir, "restored.env");
        if (!File.Exists(bindings)) return volumes;
        var lines = File.ReadAllLines(bindings).Where(l => l.Length != 0).Select(l => l.Split(new[] { '=' }, 2)).ToDictionary(parts => parts[0], parts => parts[1]);
        if (lines.Count != 5 || lines["COMPOSE_PROJECT_NAME"] != project)
            throw new IOException("恢复记录与本用户实例不匹配。");
        string group = null;
        foreach (string role in new[] { "projects", "vault", "credentials", "ipc" }) {
            string key = "SCIAUTO_" + role.ToUpperInvariant() + "_VOLUME", name = lines[key];
            var match = Regex.Match(name, "^" + Regex.Escape(project) + "_restore_([a-f0-9]{32})_" + role + "$");
            if (!match.Success || (group != null && group != match.Groups[1].Value))
                throw new IOException("恢复卷不属于同一组。");
            group = match.Groups[1].Value;
            string label = RunDocker(dockerBin, localEndpoint, null, null, false, null, "volume", "inspect", "--format", "{{index .Labels \"com.docker.compose.project\"}}/{{index .Labels \"com.docker.compose.volume\"}}", name);
            if (label != project + "/sciauto_" + role)
                throw new IOException("恢复卷的实例或角色标记不符。");
            volumes.Add(key, name);
        }
        return volumes;
    }

}
