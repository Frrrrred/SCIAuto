using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static partial class Desktop {
    internal const bool DefaultOpensExternalBrowser = false;
    static string root, stateDir, project, desktopName, currentTrayKey;
    static string Setup { get { return Path.Combine(root, "local_setup.py"); } }

    [DllImport("dwmapi.dll", PreserveSig = true)]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

    [DllImport("user32.dll")]
    static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    [DllImport("user32.dll")]
    static extern IntPtr GetThreadDesktop(uint dwThreadId);

    [DllImport("kernel32.dll")]
    static extern uint GetCurrentThreadId();

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool GetUserObjectInformation(IntPtr hObj, int nIndex, StringBuilder pvInfo, int nLength, out int lpnLengthNeeded);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool SetDllDirectory(string lpPathName);

    internal static string GetCurrentDesktopName() {
        try {
            IntPtr hDesk = GetThreadDesktop(GetCurrentThreadId());
            if (hDesk != IntPtr.Zero) {
                var sb = new StringBuilder(256);
                int needed;
                if (GetUserObjectInformation(hDesk, 2, sb, sb.Capacity * 2, out needed) && sb.Length > 0) {
                    return sb.ToString();
                }
            }
        } catch { }
        return "Default";
    }

    internal static string ResolveWebViewDataDir(bool isSelfTest) {
        if (isSelfTest) {
            return Path.Combine(stateDir, "webview2-selftest-" + Process.GetCurrentProcess().Id);
        }
        string dName = String.IsNullOrEmpty(desktopName) ? GetCurrentDesktopName() : desktopName;
        if (String.Equals(dName, "Default", StringComparison.OrdinalIgnoreCase)) {
            return Path.Combine(stateDir, "webview2");
        }
        string suffix = !String.IsNullOrEmpty(currentTrayKey) ? currentTrayKey : "isolated";
        return Path.Combine(stateDir, "webview2-" + suffix);
    }

    static void LogStartup(string message) {
        try {
            if (String.IsNullOrEmpty(stateDir)) return;
            Directory.CreateDirectory(stateDir);
            string line = String.Format(
                "[{0}] pid={1} desktop={2} {3}{4}",
                DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff"),
                Process.GetCurrentProcess().Id,
                desktopName ?? "?",
                message,
                Environment.NewLine
            );
            File.AppendAllText(Path.Combine(stateDir, "desktop-startup.log"), line, new UTF8Encoding(false));
        } catch { }
    }

    internal static bool ApplyImmersiveTitleBar(IntPtr hwnd, bool dark) {
        if (hwnd == IntPtr.Zero) return false;
        int useDark = dark ? 1 : 0;
        int hr = DwmSetWindowAttribute(hwnd, 20, ref useDark, sizeof(int));
        if (hr != 0) hr = DwmSetWindowAttribute(hwnd, 19, ref useDark, sizeof(int));
        return hr == 0;
    }

    static Font CreateUiFont(float sizePt, FontStyle style) {
        foreach (string family in new[] { "Microsoft YaHei UI", "Noto Sans SC", "Segoe UI" }) {
            try {
                Font f = new Font(family, sizePt, style);
                if (String.Equals(f.Name, family, StringComparison.OrdinalIgnoreCase)) return f;
                f.Dispose();
            } catch { }
        }
        return new Font(SystemFonts.MessageBoxFont.FontFamily, sizePt, style);
    }

    static void RegisterWebView2SearchPath() {
        string baseDir = AppDomain.CurrentDomain.BaseDirectory;
        string subDir = Path.Combine(baseDir, "third_party", "webview2");
        if (!File.Exists(Path.Combine(baseDir, "WebView2Loader.dll")) && File.Exists(Path.Combine(subDir, "WebView2Loader.dll"))) {
            try { SetDllDirectory(subDir); } catch { }
        }
        AppDomain.CurrentDomain.AssemblyResolve += (sender, eventArgs) => {
            try {
                string shortName = new AssemblyName(eventArgs.Name).Name + ".dll";
                foreach (string folder in new[] { baseDir, subDir }) {
                    string cand = Path.Combine(folder, shortName);
                    if (File.Exists(cand)) return Assembly.LoadFrom(cand);
                }
            } catch { }
            return null;
        };
    }

    static bool IsLoopbackPortListening(int port) {
        if (port <= 0 || port > 65535) return false;
        try {
            using (var client = new TcpClient()) {
                IAsyncResult ar = client.BeginConnect("127.0.0.1", port, null, null);
                if (!ar.AsyncWaitHandle.WaitOne(180)) return false;
                client.EndConnect(ar);
                return true;
            }
        } catch {
            return false;
        }
    }

    static string SessionDigest(string key) {
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(Encoding.ASCII.GetBytes(key))).Replace("-", "").ToLowerInvariant();
    }

    static Uri RunningSession(Uri previous, Func<string> readLauncher) {
        try {
            string digest = LoopbackDocker.ProbeInstance(previous.Port);
            if (digest == null) return null;
            if (previous.Fragment.Length > 1 && SessionDigest(previous.Fragment.Substring(1)) == digest) return previous;
            string raw = readLauncher();
            string prefix = "http://127.0.0.1:" + previous.Port + "/#";
            if (raw == null || !raw.StartsWith(prefix, StringComparison.Ordinal)) return null;
            string key = raw.Substring(prefix.Length);
            if (!Regex.IsMatch(key, @"\A[A-Za-z0-9_-]{43}\z") || SessionDigest(key) != digest) return null;
            return new Uri(raw);
        } catch (WebException ex) {
            if (ex.Response != null) ex.Response.Close();
        } catch (IOException) { }
          catch (UnauthorizedAccessException) { }
          catch (System.ComponentModel.Win32Exception) { }
        return null;
    }

    // Read only an existing local launcher's entry. Polls must never configure, start or rebuild a service.
    static string ExistingLauncherEntry(int port) {
        var profile = ReadJson(Path.Combine(stateDir, "setup-profile.json"));
        string mode = Convert.ToString(profile["mode"]);
        if (mode == "local-python") return File.ReadAllText(Path.Combine(stateDir, "browser-url")).Trim();
        if (mode != "local-docker") return null;
        string docker = FindDocker(true);
        return RunDocker(docker, VerifyLocalDockerEngine(docker), null, port.ToString(), true, null,
            "compose", "--env-file", Path.Combine(root, "desktop.env"), "-f", Path.Combine(stateDir, "compose.active.json"),
            "-p", project, "exec", "-T", "sciauto-web", "cat", "/home/sciauto/.sciauto-runtime/browser-url");
    }

    static Task<Uri> CheckRunningSession(Uri previous) {
        return Task.Run(() => RunningSession(previous, () => ExistingLauncherEntry(previous.Port)));
    }

    // A brief successful start must not reset the crash-loop limit.
    sealed class CrashBudget {
        int attempts;
        long next, healthySince = -1;
        internal bool TryStart(long now) {
            healthySince = -1;
            if (attempts >= 3 || now < next) return false;
            next = now + (8000L << attempts++);
            return true;
        }
        internal void Healthy(long now) {
            if (healthySince < 0) healthySince = now;
            if (now - healthySince >= 60000) {
                attempts = 0;
                next = 0;
            }
        }
    }

    // Pin the interpreter and launcher while their original service is still alive.
    // A changed or removed record (including an explicit stop) cancels the ticket.
    sealed class LocalRecovery {
        string profileHash, recordHash, python, pythonHash, setupHash;
        int pid, port;
        static string Profile { get { return Path.Combine(stateDir, "setup-profile.json"); } }
        static string Record { get { return Path.Combine(stateDir, "local-server.json"); } }

        internal static LocalRecovery Capture(Uri session) {
            try {
                if (!File.Exists(Record)) return null;
                var profileHash = Digest(Profile);
                var profile = ReadJson(Profile);
                if ((string)profile["mode"] != "local-python" ||
                    File.ReadAllText(Path.Combine(stateDir,"browser-url")).Trim() != session.AbsoluteUri) return null;
                var recordHash = Digest(Record);
                var record = ReadJson(Record);
                int pid = Convert.ToInt32(record["pid"]);
                string python = (string)profile["venvPython"];
                if ((string)record["venvPython"] != python || Convert.ToInt32(record["port"]) != session.Port ||
                    recordHash != Digest(Record) || profileHash != Digest(Profile)) return null;
                using (var process = Process.GetProcessById(pid)) {
                    if (process.StartTime.ToFileTimeUtc().ToString() != (string)record["started"] ||
                        !String.Equals(process.MainModule.FileName, python, StringComparison.OrdinalIgnoreCase)) return null;
                }
                return new LocalRecovery { pid = pid, port = session.Port, profileHash = profileHash,
                    recordHash = recordHash, python = python, pythonHash = Digest(python), setupHash = Digest(Setup) };
            } catch (Exception ex) {
                LogStartup("Service recovery unavailable: " + ex.GetType().Name);
                return null;
            }
        }

        internal Uri Recover(Uri previous, CrashBudget budget, long now) {
            if (!File.Exists(Record) || Digest(Record) != recordHash || Digest(Profile) != profileHash) return null;
            try {
                using (var process = Process.GetProcessById(pid)) {
                    if (!process.HasExited) return null;
                }
            } catch (ArgumentException) { /* PID is gone. Python checks it again under the service lock. */ }
            if (IsLoopbackPortListening(port) || Digest(Setup) != setupHash || Digest(python) != pythonHash ||
                !budget.TryStart(now)) return null;
            LogStartup("Local service exited unexpectedly. Attempting recovery.");
            string entry = RunPythonSetup(python, "recover-python", "未能自动恢复工作台",
                new[] { "--runtime", root, "--profile-hash", profileHash, "--record-hash", recordHash }, port);
            return RunningSession(previous, () => entry);
        }
    }

    static readonly string[] CanonicalRoles = new[] { "workbench", "paper", "science", "typesetter" };
    static readonly Dictionary<string, string> RoleSuffix = new Dictionary<string, string> {
        { "workbench", "workbench" },
        { "paper", "paper-mcp" },
        { "science", "science-runner" },
        { "typesetter", "typesetter" }
    };
    static readonly Dictionary<string, string> RoleDockerfile = new Dictionary<string, string> {
        { "workbench", "docker-recipe/Dockerfile.workbench" },
        { "paper", "docker-recipe/Dockerfile.paper" },
        { "science", "docker-recipe/Dockerfile.science" },
        { "typesetter", "docker-recipe/Dockerfile.typesetter" }
    };
    static readonly Dictionary<string, string[]> Mirrors = new Dictionary<string, string[]> {
        { "official", new[] { "https://deb.debian.org", "https://pypi.org/simple", "官方默认源 (deb.debian.org / pypi.org)" } },
        { "tuna", new[] { "https://mirrors.tuna.tsinghua.edu.cn", "https://pypi.tuna.tsinghua.edu.cn/simple", "清华大学 TUNA 开源镜像站" } },
        { "ustc", new[] { "https://mirrors.ustc.edu.cn", "https://pypi.mirrors.ustc.edu.cn/simple", "中国科大 USTC 开源镜像站" } }
    };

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

    static string Digest(string path) {
        using (var h = SHA256.Create())
        using (var f = File.OpenRead(path))
            return BitConverter.ToString(h.ComputeHash(f)).Replace("-", "").ToLowerInvariant();
    }

    static Dictionary<string, object> ReadJson(string path) {
        var ser = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
        return ser.Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
    }

    static void WriteJson(string path, object obj) {
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        var ser = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
        File.WriteAllText(path, ser.Serialize(obj) + "\n", new UTF8Encoding(false));
    }

    static uint DefaultUserPort() {
        string supplied = Environment.GetEnvironmentVariable("SCIAUTO_WEB_PORT");
        uint n;
        if (!String.IsNullOrEmpty(supplied)) {
            if (!UInt32.TryParse(supplied, out n) || n < 1024 || n > 65535)
                throw new IOException("无效的本机端口。");
            return n;
        }
        return AccountPort();
    }

    static uint AccountPort() {
        string sid = WindowsIdentity.GetCurrent().User.Value;
        string rid = sid.Substring(sid.LastIndexOf('-') + 1);
        return 56543 + (UInt32.Parse(rid) % 1000);
    }

    static string DefaultProjectsDir() {
        return Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "SCIAuto", "projects"
        );
    }

    static List<string> NormalizeRoles(string csv, Dictionary<string, object> profile = null) {
        if (String.IsNullOrWhiteSpace(csv)) {
            object saved;
            if (profile != null && profile.TryGetValue("roles", out saved) && saved is System.Collections.IList)
                csv = String.Join(",", ((System.Collections.IList)saved).Cast<object>().Select(item => Convert.ToString(item)));
            if (String.IsNullOrWhiteSpace(csv)) {
                // Only legacy Docker profiles without a list retain the original three roles.
                if (profile == null || SavedMode(profile) != "local-docker")
                    return CanonicalRoles.ToList();
                csv = "workbench,paper,science";
            }
        }
        var req = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { "workbench" };
        foreach (string item in csv.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries)) {
            string k = item.Trim().ToLowerInvariant();
            if (!RoleSuffix.ContainsKey(k)) throw new ArgumentException("未知的容器角色: " + k);
            req.Add(k);
        }
        return CanonicalRoles.Where(r => req.Contains(r)).ToList();
    }

    static Dictionary<string, object> RoleService(string role, string image, string port) {
        const string probe =
            "import http.client,json,sys; " +
            "c=http.client.HTTPConnection('127.0.0.1',int(sys.argv[1]),timeout=3); " +
            "c.request('GET','/healthz'); r=c.getresponse(); h=json.load(r); " +
            "sys.exit(0 if r.status==200 and h.get('ok') is True and h.get(sys.argv[2])==sys.argv[3] else 1)";
        bool paper = role == "paper";
        var env = new Dictionary<string, object> { { "SCIAUTO_INTERNAL_RPC_SECRET_FILE", "/run/sciauto-ipc/rpc.secret" } };
        var volumes = new List<string> { "sciauto_ipc:/run/sciauto-ipc:ro" };
        var service = new Dictionary<string, object> {
            { "image", image },
            { "healthcheck", new Dictionary<string, object> {
                { "test", new[] { "CMD", "python3", "-I", "-c", probe, port, paper ? "service" : "role", paper ? "sciauto-research-mcp" : role } },
                { "interval", "20s" }, { "timeout", "5s" }, { "start_period", "15s" }, { "retries", 3 }
            } },
            { "environment", env }, { "volumes", volumes },
            { "depends_on", new Dictionary<string, object> { { "sciauto-ipc-init", new { condition = "service_completed_successfully" } } } },
            { "read_only", true },
            { "tmpfs", new[] { "/tmp:rw,nosuid,nodev,size=" + (paper ? "128m" : "256m") } },
            { "cap_drop", new[] { "ALL" } },
            { "security_opt", new[] { "no-new-privileges:true" } },
            { "restart", "unless-stopped" }
        };
        if (paper) {
            service["command"] = new[] { "python3", "-B", "-m", "workbench.research_mcp_server", "--bind", "0.0.0.0", "--http-port", port };
            service["networks"] = new[] { "sciauto_egress", "sciauto_mcp_net" };
            service["extra_hosts"] = new[] { "host.docker.internal:host-gateway" };
        } else {
            service["working_dir"] = "/workspace";
            service["command"] = new[] { "python3", "-B", "/app/docker/sandbox_runner.py", "--role", role, "--port", port, "--workspace", "/workspace" };
            service["networks"] = new[] { "sciauto_sandbox" };
            service["cap_add"] = new[] { "SETUID", "SETGID", "CHOWN", "FOWNER", "DAC_OVERRIDE" };
            env["SCIAUTO_ROLE_IMAGE"] = image;
            volumes.Insert(0, "sciauto_projects:/workspace");
            if (role == "science") volumes.Add("sciauto_packages:/var/lib/sciauto-packages");
        }
        return service;
    }

    const string RendererMount = "/opt/sciauto-dist";

    static string RendererVolume(string dist) {
        return Path.GetFullPath(dist).Replace('\\', '/') + ":" + RendererMount + ":ro";
    }

    static Dictionary<string, object> BuildLocalComposeObject(List<string> roles, string version, int port, string localDistDir = null, string hostPairDir = null) {
        string wbImg = "local/sciauto-workbench:" + version;
        string pStr = port.ToString();
        var depends = new Dictionary<string, object> {
            { "sciauto-ipc-init", new Dictionary<string, object> { { "condition", "service_completed_successfully" } } }
        };

        var webEnv = new Dictionary<string, object> {
            { "SCIAUTO_CONTAINER_MODE", "1" },
            { "SCIAUTO_BIND_HOST", "0.0.0.0" },
            { "SCIAUTO_PROJECTS_ROOT", "/data/projects" },
            { "SCIAUTO_GATEWAY_URL", "${SCIAUTO_GATEWAY_URL:-}" },
            { "SCIAUTO_INTERNAL_RPC_SECRET_FILE", "/run/sciauto-ipc/rpc.secret" },
        };
        var webVolumes = new List<string> {
            "sciauto_projects:/data/projects",
            "sciauto_vault:/home/sciauto/.sciauto_blind_vault",
            "sciauto_credentials:/home/sciauto/.config/sciauto/credentials",
            "sciauto_ipc:/run/sciauto-ipc"
        };
        if (!String.IsNullOrWhiteSpace(localDistDir) && File.Exists(Path.Combine(localDistDir, "index.html"))) {
            webEnv["SCIAUTO_DIST_DIR"] = RendererMount;
            webVolumes.Add(RendererVolume(localDistDir));
        }
        if (!String.IsNullOrWhiteSpace(hostPairDir)
            && File.Exists(Path.Combine(hostPairDir, "pair.json"))
            && File.Exists(Path.Combine(hostPairDir, "host.pem"))) {
            webEnv["SCIAUTO_HOST_PAIR"] = "/run/sciauto-host-pair";
            webVolumes.Add(Path.GetFullPath(hostPairDir).Replace('\\', '/') + ":/run/sciauto-host-pair:ro");
        }

        var services = new Dictionary<string, object>();
        services["sciauto-ipc-init"] = new Dictionary<string, object> {
            { "image", wbImg },
            { "command", new[] { "python3", "-B", "-c", "import os, pathlib, secrets; p = pathlib.Path('/run/sciauto-ipc/rpc.secret'); p.parent.mkdir(parents=True, exist_ok=True); os.chmod(p.parent, 0o700); p.write_text(secrets.token_hex(32) + '\\n', encoding='utf-8') if not p.is_file() or len(p.read_text(encoding='utf-8').strip()) < 32 else None; os.chmod(p, 0o600)" } },
            { "volumes", new[] { "sciauto_ipc:/run/sciauto-ipc" } },
            { "networks", new[] { "sciauto_sandbox" } },
            { "cap_drop", new[] { "ALL" } },
            { "security_opt", new[] { "no-new-privileges:true" } },
            { "restart", "no" }
        };
        services["sciauto-web"] = new Dictionary<string, object> {
            { "image", wbImg },
            { "command", new[] { "sciauto-workbench", "--no-browser", "--port", "${SCIAUTO_WEB_PORT:-" + pStr + "}", "--library", "/data/projects" } },
            { "healthcheck", new Dictionary<string, object> {
                { "test", new[] { "CMD", "python3", "-c", "import socket; socket.create_connection(('127.0.0.1', ${SCIAUTO_WEB_PORT:-" + pStr + "}), 3).close()" } },
                { "start_period", "20s" }, { "interval", "20s" }, { "timeout", "5s" }, { "retries", 3 }
            } },
            { "ports", new[] { "127.0.0.1:${SCIAUTO_WEB_PORT:-" + pStr + "}:${SCIAUTO_WEB_PORT:-" + pStr + "}" } },
            { "environment", webEnv },
            { "volumes", webVolumes.ToArray() },
            { "networks", new[] { "sciauto_egress", "sciauto_sandbox", "sciauto_mcp_net" } },
            { "extra_hosts", new[] { "host.docker.internal:host-gateway" } },
            { "depends_on", depends },
            { "security_opt", new[] { "no-new-privileges:true" } },
            { "restart", "unless-stopped" }
        };

        var endpoints = new[] {
            new { Role = "science", Key = "SCIAUTO_SCIENCE_RPC_URL", Port = "8765" },
            new { Role = "paper", Key = "SCIAUTO_PAPER_MCP_URL", Port = "8766" },
            new { Role = "typesetter", Key = "SCIAUTO_TYPESETTER_RPC_URL", Port = "8767" }
        };
        foreach (var rpc in endpoints) {
            string name = "sciauto-" + RoleSuffix[rpc.Role];
            bool enabled = roles.Contains(rpc.Role);
            webEnv[rpc.Key] = enabled ? "http://" + name + ":" + rpc.Port : "";
            if (!enabled) continue;
            depends[name] = new { condition = "service_healthy" };
            services[name] = RoleService(rpc.Role, "local/" + name + ":" + version, rpc.Port);
        }

        return new Dictionary<string, object> {
            { "services", services },
            { "networks", new Dictionary<string, object> {
                { "sciauto_egress", new Dictionary<string, object> { { "driver", "bridge" } } },
                { "sciauto_mcp_net", new Dictionary<string, object> { { "driver", "bridge" }, { "internal", true } } },
                { "sciauto_sandbox", new Dictionary<string, object> { { "driver", "bridge" }, { "internal", true } } }
            } },
            { "volumes", new Dictionary<string, object> {
                { "sciauto_packages", new Dictionary<string, object>() },
                { "sciauto_projects", new Dictionary<string, object> { { "name", "${SCIAUTO_PROJECTS_VOLUME:-${COMPOSE_PROJECT_NAME}_sciauto_projects}" } } },
                { "sciauto_vault", new Dictionary<string, object> { { "name", "${SCIAUTO_VAULT_VOLUME:-${COMPOSE_PROJECT_NAME}_sciauto_vault}" } } },
                { "sciauto_credentials", new Dictionary<string, object> { { "name", "${SCIAUTO_CREDENTIALS_VOLUME:-${COMPOSE_PROJECT_NAME}_sciauto_credentials}" } } },
                { "sciauto_ipc", new Dictionary<string, object> { { "name", "${SCIAUTO_IPC_VOLUME:-${COMPOSE_PROJECT_NAME}_sciauto_ipc}" } } }
            } }
        };
    }

    static IEnumerable<string> HostPythonCandidates() {
        yield return Environment.GetEnvironmentVariable("SCIAUTO_PYTHON");
        if (!String.IsNullOrEmpty(stateDir)) yield return ManagedPython.Executable(stateDir);
        foreach (string name in new[] { "VIRTUAL_ENV", "CONDA_PREFIX" }) {
            string rootDir = Environment.GetEnvironmentVariable(name);
            if (String.IsNullOrWhiteSpace(rootDir) || !Path.IsPathRooted(rootDir)) continue;
            yield return Path.Combine(rootDir, "Scripts", "python.exe");
            yield return Path.Combine(rootDir, "python.exe");
        }
        string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        foreach (string d in PythonSubdirs(Path.Combine(local, "Programs", "Python"), "Python*").OrderByDescending(x => x))
            yield return Path.Combine(d, "python.exe");
        var envDirs = (Environment.GetEnvironmentVariable("CONDA_ENVS_PATH") ?? "").Split(Path.PathSeparator).ToList();
        envDirs.Add(Path.Combine(home, ".conda", "envs"));
        foreach (string rootDir in new[] { Path.Combine(home, "miniconda3"), Path.Combine(home, "anaconda3") }) {
            yield return Path.Combine(rootDir, "python.exe");
            envDirs.Add(Path.Combine(rootDir, "envs"));
        }
        foreach (string folder in envDirs) {
            foreach (string d in PythonSubdirs(folder.Trim('"'), "*")) yield return Path.Combine(d, "python.exe");
        }
        foreach (string folder in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator)) {
            string d = folder.Trim('"');
            if (Path.IsPathRooted(d) && !d.TrimEnd('\\', '/').EndsWith(@"\Microsoft\WindowsApps", StringComparison.OrdinalIgnoreCase))
                yield return Path.Combine(d, "python.exe");
        }
    }

    static string[] PythonSubdirs(string folder, string pattern) {
        try {
            if (Path.IsPathRooted(folder) && Directory.Exists(folder)) return Directory.GetDirectories(folder, pattern);
        } catch (IOException) { } catch (UnauthorizedAccessException) { }
        return new string[0];
    }

    static IEnumerable<string> DiscoverHostPythons(CancellationToken cancellation = default(CancellationToken)) {
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string cand in HostPythonCandidates()) {
            cancellation.ThrowIfCancellationRequested();
            if (String.IsNullOrWhiteSpace(cand) || !File.Exists(cand)) continue;
            string full = Path.GetFullPath(cand);
            if (!seen.Add(full)) continue;
            bool valid;
            try {
                var info = new ProcessStartInfo(full, "-I -B -c \"import sys, venv; sys.exit(sys.version_info < (3,11))\"") {
                    UseShellExecute = false, CreateNoWindow = true
                };
                using (var p = Process.Start(info)) {
                    if (!p.WaitForExit(5000)) {
                        p.Kill();
                        continue;
                    }
                    valid = p.ExitCode == 0;
                }
            } catch (System.ComponentModel.Win32Exception) { continue; }
              catch (InvalidOperationException) { continue; }
            if (valid) yield return full;
        }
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
        return args[0] == "info" || (args.Length > 1 && args[1] == "inspect");
    }

    static string RunDocker(string dockerBin, string localEndpoint, Dictionary<string, string> volumes, string port, bool optional, Action<string> log, params string[] args) {
        var command = localEndpoint == null ? args : new[] { "--host", localEndpoint }.Concat(args).ToArray();
        var info = new ProcessStartInfo(dockerBin, String.Join(" ", command.Select(Quote))) {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true,
            RedirectStandardError = true, WorkingDirectory = root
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
            if (DockerProbe(args) && !p.WaitForExit(10000)) {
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

    static string ResolveStaticDist() {
        string mode = (Environment.GetEnvironmentVariable("SCIAUTO_UI_MODE") ?? "").Trim();
        if (String.Equals(mode, "open", StringComparison.OrdinalIgnoreCase)) return null;
        string dist = (Environment.GetEnvironmentVariable("SCIAUTO_DIST_DIR") ?? "").Trim();
        if (dist.Length == 0 || dist.IndexOfAny(Path.GetInvalidPathChars()) >= 0) return null;
        return File.Exists(Path.Combine(dist, "index.html")) ? Path.GetFullPath(dist) : null;
    }

    sealed class DockerOptions {
        internal string Python, Bundle, VerificationFile, VerificationFileHash;
        internal string Expected = null; // Compatibility with callers supplying an existing pin.
        internal bool FromSource, Hindsight;
        internal Action<string> Phase;
        internal bool Importing { get { return !String.IsNullOrEmpty(Bundle); } }
    }

    static string SelectedHostPython(Dictionary<string, object> profile) {
        return profile != null && profile.ContainsKey("hostPython") ? Convert.ToString(profile["hostPython"]) : "";
    }

    static string HostPython(string selection, bool allowBundled = false) {
        if (ManagedPython.IsManaged(stateDir, selection) && !ManagedPython.Ready(selection)) {
            if (allowBundled && ManagedPython.Bundled(root))
                return ManagedPython.Prepare(root, stateDir, message => { }, true);
            return null;
        }
        if (String.IsNullOrWhiteSpace(selection)) {
            // Profiles predating hostPython have no stored interpreter. Reuse a valid
            // explicit override, otherwise the offline archive needs no earlier setup.
            if (allowBundled && ManagedPython.Bundled(root) &&
                String.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("SCIAUTO_PYTHON")))
                return ManagedPython.Prepare(root, stateDir, message => { }, true);
            return DiscoverHostPythons().FirstOrDefault();
        }
        if (!Path.IsPathRooted(selection) || !File.Exists(selection) ||
            !String.Equals(Path.GetFileName(selection), "python.exe", StringComparison.OrdinalIgnoreCase)) return null;
        return Path.GetFullPath(selection);
    }

    static void VerifyHelper(Dictionary<string, object> manifest, string script, string key) {
        if (!manifest.ContainsKey(key) || !File.Exists(script) || Digest(script) != Convert.ToString(manifest[key]))
            throw new InvalidDataException("安装助手校验失败，请使用完整的同版安装包。");
    }

    static string hostPairWarning;
    const string MissingHostPython = "未找到宿主 Python 3.11+。请在 Docker 设置中选择解释器或配置专用版。";
    const string PairHelp = "模型配对未就绪。请检查本机 127.0.0.1 回环连接、Python 3.11+、Windows PowerShell 和 .NET 证书支持或已有 OpenSSL，以及 host-pair.log。";

    static bool RequiresHostPair(Dictionary<string,object> profile) {
        return (profile.ContainsKey("hostPairDir") && !String.IsNullOrWhiteSpace(Convert.ToString(profile["hostPairDir"]))) ||
               (profile.ContainsKey("requireHostPair") && Equals(profile["requireHostPair"],true));
    }

    static void GuardHostPair(Dictionary<string,object> previous, bool fromSource, string mount) {
        if ((fromSource || RequiresHostPair(previous)) && String.IsNullOrWhiteSpace(mount))
            throw new IOException(PairHelp + " 已保留原配置，请恢复配对后重试。");
    }

    static string TryEnsureHostPairMount(string selection, Action<string> log) {
        hostPairWarning = null;
        try {
            string python = HostPython(selection, allowBundled: true);
            if (python == null) hostPairWarning = MissingHostPython;
            else {
                VerifyHelper(ReadJson(Path.Combine(root, "components.json")), Setup, "localSetupSHA256");
                string output = RunPythonSetup(python, "ensure-host-pair", PairHelp, new[] { "--runtime", root });
                var result = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(output);
                string pair = Path.Combine(stateDir, "host-pair");
                if (result != null && result.ContainsKey("available") && Object.Equals(result["available"], true)
                        && String.Equals(pair, Convert.ToString(result["pairDir"]), StringComparison.OrdinalIgnoreCase)
                        && File.Exists(Path.Combine(pair, "pair.json")) && File.Exists(Path.Combine(pair, "host.pem"))) {
                    if (log != null) log("宿主模型配对服务已就绪，模型和账户需在本机配置。");
                    return pair;
                }
                hostPairWarning = PairHelp;
            }
        } catch (InvalidDataException ex) { hostPairWarning = ex.Message; }
          catch (Exception) { hostPairWarning = PairHelp; }
        hostPairWarning += " 容器仍可独立使用，本机 CC Switch 等连接暂不可用。";
        LogStartup(hostPairWarning);
        if (log != null) log(hostPairWarning);
        return null;
    }

    static bool TryStopHostPairDaemon() {
        string record = Path.Combine(stateDir, "host-pair-daemon.json");
        if (!File.Exists(record)) return true;
        try {
            string profile = Path.Combine(stateDir, "setup-profile.json");
            string python = HostPython(File.Exists(profile) ? SelectedHostPython(ReadJson(profile)) : "");
            if (python == null) return false;
            VerifyHelper(ReadJson(Path.Combine(root, "components.json")), Setup, "localSetupSHA256");
            RunPythonSetup(python, "stop-host-pair", "无法停止宿主配对服务");
            return !File.Exists(record);
        } catch (Exception) { LogStartup("未确认宿主模型配对已停止。"); return false; }
    }

    static void ImportEnvironment(DockerOptions options, Dictionary<string, object> manifest, List<string> roles,
                                  string dockerBin, string endpoint) {
        string expected = (options.Expected ?? "").Trim().ToLowerInvariant();
        string index = Path.Combine(options.Bundle, "environment-lock.json");
        bool fromFile = !String.IsNullOrEmpty(options.VerificationFile);
        if (!File.Exists(index) || new FileInfo(index).Length > (4 << 20) ||
            (fromFile ? expected.Length != 0 : !Regex.IsMatch(expected, @"\A[a-f0-9]{64}\z") || Digest(index) != expected))
            throw new InvalidDataException("环境清单无法核对，请检查环境包及独立校验信息。");
        string proof = fromFile ? IndependentProof(ScienceLocalPath(options.Bundle, true), options.VerificationFile) : null;
        // Only the helper's file-verification path establishes trust. The
        // local manifest hash binds its receipt to the selected package.
        if (fromFile) expected = Digest(index);
        string helper = Path.Combine(root, "environment_bundle.py");
        VerifyHelper(manifest, Setup, "localSetupSHA256");
        VerifyHelper(manifest, helper, "environmentBundleSHA256");
        string python = HostPython(options.Python, allowBundled: true);
        if (python == null) throw new IOException(MissingHostPython);
        string output;
        using (var held = fromFile ? File.OpenRead(proof) : null) {
            if (fromFile && (held.Length > 2048 || Digest(proof) != options.VerificationFileHash))
                throw new InvalidDataException("校验文件已改变，请重新选择。");
            output = RunPythonTool(python, new[] { "-ISB", "-X", "utf8", helper, "import", options.Bundle,
                fromFile ? "--verification-file" : "--sha256", fromFile ? proof : expected,
                "--roles", String.Join(",", roles), "--docker-bin", dockerBin, "--docker-host", endpoint },
                "import", "环境包导入失败", null);
        }
        var receipt = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(output);
        object action, digest, imported, trust;
        if (receipt == null || !receipt.TryGetValue("action", out action) || !Object.Equals(action, "import")
            || (fromFile && (!receipt.TryGetValue("trustSource", out trust) || !Object.Equals(trust, "file")))
            || !receipt.TryGetValue("sha256", out digest) || !Object.Equals(digest, expected)
            || !receipt.TryGetValue("roles", out imported) || !(imported is System.Collections.IList)
            || !((System.Collections.IList)imported).Cast<object>().SequenceEqual(roles.Cast<object>()))
            throw new InvalidDataException("无法核对环境包导入回执，未启动联网构建。");
    }

    const string MemoryImage = "local/sciautomemory:1.1.0-r1";

    static bool ConfirmMemoryDownload(IWin32Window owner, bool downloadPython) {
        string details = "从 SCIAuto 的 GitHub 发布页单独下载 SCIAutoMemory（Linux x64），核对 SHA-256 后导入本机 Docker。" +
            "\n\n镜像标签  " + MemoryImage +
            (downloadPython ? "\n将先从 python.org 下载 SCIAuto 专用 Python。" : "") +
            "\n\n不会构建工作台镜像、保存向导设置、启动记忆服务或访问已有记忆。";
        return MessageBox.Show(owner, details, "下载 SCIAutoMemory", MessageBoxButtons.OKCancel,
            MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) == DialogResult.OK;
    }

    // This independent action is also available while an existing workbench is open.
    static void DownloadMemory(string selection) {
        string docker = FindDocker(true);
        FetchMemoryImage(selection, ReadJson(Path.Combine(root, "components.json")), docker, VerifyLocalDockerEngine(docker));
    }

    static int DownloadMemoryCommand(string[] args, bool quiet) {
        if (args.Any(a => a != "--download-memory" && a != "--quiet" && a != "--configure" && a != "--setup" &&
                    a != "--mode=local-docker" && !a.StartsWith("--python=", StringComparison.Ordinal)))
            throw new ArgumentException("请单独使用 --download-memory，不能同时构建或修改工作台设置。");
        string py = args.SingleOrDefault(a => a.StartsWith("--python=", StringComparison.Ordinal));
        string profile = Path.Combine(stateDir, "setup-profile.json");
        string selection = py != null ? py.Substring("--python=".Length).Trim() :
            File.Exists(profile) ? SelectedHostPython(ReadJson(profile)) : "";
        if (!quiet && !ConfirmMemoryDownload(null, false)) return 1;
        DownloadMemory(selection);
        if (!quiet) MessageBox.Show("已导入 " + MemoryImage + "，未启动服务。", "SCIAutoMemory");
        return 0;
    }

    static void FetchMemoryImage(string selection, Dictionary<string, object> manifest, string docker, string endpoint) {
        VerifyHelper(manifest, Setup, "localSetupSHA256");
        string python = HostPython(selection, allowBundled: true);
        if (python == null) throw new IOException(MissingHostPython);
        string output = RunPythonTool(python, new[] { "-ISB", "-X", "utf8", Setup, "fetch-memory",
            "--runtime", root, "--docker-host", endpoint, "--docker-bin", docker },
            "fetch-memory", "SCIAutoMemory 下载或导入失败", null);
        var receipt = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(output);
        object ok, image;
        if (receipt == null || !receipt.TryGetValue("ok", out ok) || !Equals(ok, true) ||
            !receipt.TryGetValue("image", out image) || !Equals(image, MemoryImage))
            throw new InvalidDataException("未能确认 SCIAutoMemory 镜像已正确导入，请检查本机镜像列表。");
    }

    sealed class ActiveServiceException : InvalidOperationException {
        internal ActiveServiceException() : base(
            "当前服务仍在运行，设置未更改。请等待任务完成，在托盘选择「停止服务并退出」，" +
            "再从开始菜单打开「配置 SCIAuto 环境」。") { }
    }

    // The stop command uses the saved profile. Keep its original target until the user stops it.
    static Dictionary<string, object> GuardRunningConfiguration(string mode, int port, Func<int, bool> listening) {
        string path = Path.Combine(stateDir, "setup-profile.json");
        if (!File.Exists(path)) return new Dictionary<string, object>();
        var profile = ReadJson(path);
        int previous = SavedPort(profile);
        // Python configuration writes to the active virtual environment even if the port is unchanged.
        if (mode == "local-docker" && SavedMode(profile) == mode && previous == port) return profile;
        int supplied;
        if (listening(previous) || (Int32.TryParse(Environment.GetEnvironmentVariable("SCIAUTO_WEB_PORT"), out supplied) &&
            supplied != previous && listening(supplied))) throw new ActiveServiceException();
        return profile;
    }

    // msvcrt.locking in local_setup.py owns the same byte. Never hold this
    // handle while asking the Python launcher to acquire its own service lock.
    static FileStream AcquireLocalServiceLock(int waitMs = 45000) {
        Directory.CreateDirectory(stateDir);
        var handle = new FileStream(Path.Combine(stateDir, "local-server.lock"),
            FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.ReadWrite);
        try {
            var timer = Stopwatch.StartNew();
            while (true) {
                try {
                    handle.Lock(0, 1);
                    return handle;
                } catch (IOException ex) {
                    if ((ex.HResult & 0xffff) != 33) throw; // ERROR_LOCK_VIOLATION
                    if (timer.ElapsedMilliseconds >= waitMs)
                        throw new IOException("本机工作台正在启动或更改配置，请稍后再试。", ex);
                    Thread.Sleep(100);
                }
            }
        } catch {
            handle.Dispose();
            throw;
        }
    }

    static string SavedMode(Dictionary<string, object> profile) {
        if (profile.ContainsKey("mode")) return Convert.ToString(profile["mode"]);
        bool python = profile.ContainsKey("venvPython") || profile.ContainsKey("basePython");
        bool docker = profile.ContainsKey("roles") || profile.ContainsKey("imagesBuilt") || profile.ContainsKey("composeFile");
        if (python == docker) return "";
        return python ? "local-python" : "local-docker";
    }

    static Dictionary<string, object> ReadDockerProfile(string path) {
        var profile = ReadJson(path);
        if (SavedMode(profile) != "local-docker")
            throw new IOException("本地运行模式已更改或尚未配置，请重新打开工作台。");
        return profile;
    }

    static void ReplaceSettingsFile(string staged, string path, string backup) {
        if (File.Exists(path)) File.Replace(staged, path, backup);
        else File.Move(staged, path);
    }

    static void PublishProfile(string path, object settings) {
        string staged = path + "." + Guid.NewGuid().ToString("N");
        try {
            WriteJson(staged, settings);
            ReplaceSettingsFile(staged, path, null);
        } finally {
            File.Delete(staged);
        }
    }

    // Offer withdrawal only for the exact one-shot request written by the
    // Windows uninstaller, still bound to the user's unchanged Python profile.
    static string PendingReinstall() {
        if (String.IsNullOrEmpty(stateDir) || !Path.IsPathRooted(stateDir) || stateDir.StartsWith(@"\\")) return null;
        try {
            string request=Path.Combine(stateDir,"reinstall-python.json");
            string profile=Path.Combine(stateDir,"setup-profile.json");
            if (!File.Exists(request)) return null;
            for (var dir=new DirectoryInfo(stateDir); dir!=null; dir=dir.Parent)
                if ((dir.Attributes & FileAttributes.ReparsePoint)!=0) return null;
            if (((File.GetAttributes(request)|File.GetAttributes(profile)) & FileAttributes.ReparsePoint)!=0 ||
                new FileInfo(request).Length>2048 || new FileInfo(profile).Length>1048576) return null;
            using (var file=File.OpenRead(request))
            using (var saved=File.OpenRead(profile)) {
                string expected="{\"schemaVersion\":1,\"profileSHA256\":\""+Digest(profile)+"\"}\n";
                var settings=ReadJson(profile);
                if (file.Length!=expected.Length || File.ReadAllText(request)!=expected ||
                    settings==null || SavedMode(settings)!="local-python") return null;
                return expected + File.GetLastWriteTimeUtc(request).Ticks + "/" + File.GetLastWriteTimeUtc(profile).Ticks;
            }
        } catch (IOException) { return null; }
          catch (UnauthorizedAccessException) { return null; }
          catch (ArgumentException) { return null; }
          catch (InvalidOperationException) { return null; }
    }

    static void WithdrawReinstall(string expected) {
        using (AcquireLocalServiceLock(0)) {
            if (expected==null || expected!=PendingReinstall())
                throw new IOException("重建请求或配置已变化，请重新打开配置窗口。");
            // Retain the small original receipt under an inactive, unique name.
            File.Move(Path.Combine(stateDir,"reinstall-python.json"),
                      Path.Combine(stateDir,"reinstall-python.withdrawn-"+Guid.NewGuid().ToString("N")+".json"));
        }
    }

    static void CheckPendingPythonReinstall() {
        string request = Path.Combine(stateDir,"reinstall-python.json");
        try { File.GetAttributes(request); }
        catch (FileNotFoundException) { return; }
        catch (DirectoryNotFoundException) { return; }
        throw new IOException("请先确认或撤销 Python 重建。若请求已过期，请核对后移出 " + request + "，再切换 Docker。");
    }

    static void CommitDockerConfiguration(string compose, object services, object settings) {
        CheckPendingPythonReinstall();
        string profile = Path.Combine(stateDir, "setup-profile.json");
        string suffix = "." + Guid.NewGuid().ToString("N");
        string backup = compose + suffix + ".bak";
        // Stage both files before publishing either. Keep the old compose file until the profile is committed.
        using (new FileStream(compose + ".lock", FileMode.OpenOrCreate, FileAccess.ReadWrite,
                FileShare.None, 1, FileOptions.DeleteOnClose)) {
            try {
                WriteJson(compose + suffix, services);
                var saved = settings as Dictionary<string, object>;
                if (saved != null) {
                    saved["composeSHA256"] = Digest(compose + suffix);
                    // Persist before publishing the pair. A healthy container may still use old mounts.
                    saved["pendingCompose"] = true;
                    saved["pendingAcceptance"] = true;
                }
                WriteJson(profile + suffix, settings);
                ReplaceSettingsFile(compose + suffix, compose, backup);
                try {
                    ReplaceSettingsFile(profile + suffix, profile, null);
                } catch {
                    if (File.Exists(backup)) ReplaceSettingsFile(backup, compose, null);
                    else File.Delete(compose);
                    throw;
                }
                // The new pair is live. A scanner holding the backup must not turn success into a failed save.
                try { File.Delete(backup); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            } finally {
                File.Delete(compose + suffix);
                File.Delete(profile + suffix);
            }
        }
    }

    static string DockerTag(string role, string version) {
        return "local/sciauto-" + RoleSuffix[role] + ":" + version;
    }

    static string RoleDigest(Dictionary<string, object> manifest, string role, string key) {
        if (!manifest.ContainsKey("roles")) return "";
        var entries = (Dictionary<string, object>)manifest["roles"];
        if (!entries.ContainsKey(role)) return "";
        var spec = (Dictionary<string, object>)entries[role];
        if (!spec.ContainsKey(key)) return "";
        string digest = Convert.ToString(spec[key]);
        if (!Regex.IsMatch(digest, @"\A[a-f0-9]{64}\z"))
            throw new InvalidDataException("组件摘要无效，请重新安装工作台。");
        return digest;
    }

    static string DockerLabels(string dockerBin, string endpoint, string tag) {
        return RunDocker(dockerBin, endpoint, null, null, true, null, "image", "inspect", "--format",
            "{{index .Config.Labels \"org.opencontainers.image.revision\"}}|{{index .Config.Labels \"io.sciauto.role-input\"}}", tag);
    }

    static List<string> DockerBuildPlan(Dictionary<string, object> profile, Dictionary<string, object> manifest,
                                         IEnumerable<string> roles, Func<string, string> inspect, bool fromSource = false) {
        if (fromSource) return CanonicalRoles.ToList();
        bool legacyDrift = ProfileNeedsDockerRebuild(profile, manifest);
        var pending = new List<string>();
        foreach (string role in roles) {
            string tag = DockerTag(role, Convert.ToString(manifest["version"]));
            string[] labels = inspect(tag).Trim().Split('|');
            string expected = RoleDigest(manifest, role, "inputSHA256");
            bool stale = expected.Length > 0 ? labels.Length != 2 || labels[1] != expected
                : legacyDrift || labels[0].Length == 0 || labels[0] != Convert.ToString(manifest["applicationCommit"]);
            if (stale) pending.Add(role);
        }
        return pending;
    }

    sealed class ImageBuild {
        internal string Tag, Candidate, Digest;
        internal string[] Arguments;
    }

    // Verify every selected recipe before starting the first download. SCIAutoMemory
    // has a private local tag, and never participates in the workbench Compose stack.
    static IEnumerable<ImageBuild> LocalImageBuilds(List<string> pending, Dictionary<string,object> manifest,
                                                     string[] mirrors, DockerOptions options) {
        var requests = options.Hindsight ? pending.Concat(new[]{"hindsight"}) : pending;
        foreach (string role in requests) {
            string tag, df, digest;
            var command = new List<string>{"build", "--pull=false"};
            if (options.FromSource) command.Add("--no-cache");
            if (role == "hindsight") {
                df = Path.Combine(root,"docker-recipe","Dockerfile.hindsight");
                VerifyHelper(manifest,df,"hindsightRecipeSHA256");
                digest = Convert.ToString(manifest["hindsightRecipeSHA256"]);
                tag = manifest.ContainsKey("hindsightImage") ? Convert.ToString(manifest["hindsightImage"]) : "";
                command.AddRange(new[]{"--build-arg","APT_MIRROR=" + mirrors[0],
                    "--build-arg","PYPI_MIRROR=" + mirrors[1],
                    "--build-arg","SOURCE_COMMIT=" + Convert.ToString(manifest["applicationCommit"])});
                if (tag != "local/sciautomemory:1.1.0-source" &&
                    !Regex.IsMatch(tag, @"\Alocal/sciauto-hindsight:[A-Za-z0-9][A-Za-z0-9_.-]{0,80}\z"))
                    throw new InvalidDataException("SCIAutoMemory 本地镜像标签无效。");
            } else {
                string version = Convert.ToString(manifest["version"]);
                tag = DockerTag(role,version);
                df = Path.Combine(root, RoleDockerfile[role].Replace('/', Path.DirectorySeparatorChar));
                string recipe = RoleDigest(manifest,role,"dockerfileSHA256");
                if (recipe.Length != 0 ? Digest(df) != recipe : options.FromSource)
                    throw new InvalidDataException("镜像构建文件校验失败，请重新安装工作台。");
                digest = RoleDigest(manifest,role,"inputSHA256");
                if (digest.Length == 0) digest = Convert.ToString(manifest["wheelSHA256"]);
                command.AddRange(new[]{"--build-arg","APT_MIRROR=" + mirrors[0],
                    "--build-arg","PYPI_MIRROR=" + mirrors[1],
                    "--build-arg","SOURCE_COMMIT=" + Convert.ToString(manifest["applicationCommit"]),
                    "--build-arg","VERSION=" + version});
            }
            string candidate = tag + "-build-" + Guid.NewGuid().ToString("N");
            command.AddRange(new[]{"--label","io.sciauto.role-input=" + digest,"-f",df,"-t",candidate,root});
            yield return new ImageBuild { Tag=tag, Candidate=candidate, Digest=digest, Arguments=command.ToArray() };
        }
    }

    static string BackupDockerTag(Func<string[], string> docker, string tag, string candidate) {
        string id;
        try {
            id = docker(new[] { "image", "inspect", "--format", "{{.Id}}", tag });
        } catch (IOException ex) {
            if (ex.Message.IndexOf("no such image", StringComparison.OrdinalIgnoreCase) < 0 &&
                ex.Message.IndexOf("no such object", StringComparison.OrdinalIgnoreCase) < 0) throw;
            return null;
        }
        string previous = candidate + "-previous";
        docker(new[] { "image", "tag", id.Trim(), previous });
        return previous;
    }

    static void CommitDockerTags(Dictionary<string, string> staged, Func<string[], string> docker, Action save) {
        var backups = new Dictionary<string, string>();
        var changed = new Stack<string>();
        try {
            foreach (var item in staged) {
                backups[item.Key] = BackupDockerTag(docker, item.Key, item.Value);
                docker(new[] { "image", "tag", item.Value, item.Key });
                changed.Push(item.Key);
            }
            save();
        } catch (Exception ex) {
            var failed = new List<string>();
            foreach (string tag in changed) {
                string old = backups[tag];
                try {
                    docker(old == null ? new[] { "image", "rm", tag } : new[] { "image", "tag", old, tag });
                } catch (Exception) {
                    failed.Add(old ?? tag);
                    backups.Remove(tag); // A failed restoration must retain its backup.
                }
            }
            if (failed.Count != 0)
                throw new IOException("Docker 未能完整恢复原镜像，请检查以下标签：" + String.Join(", ", failed), ex);
            throw;
        } finally {
            var saved = backups.Values.Where(value => value != null).ToArray();
            if (saved.Length > 0) {
                // Only untag this transaction's private backups. A running service may still use the old ID.
                try { docker(new[] { "image", "rm", "--no-prune", "--force" }.Concat(saved).ToArray()); }
                catch (IOException) { LogStartup("Unable to remove temporary Docker backup tags."); }
            }
        }
    }

    static void ConfigureLocalDocker(List<string> roles, string mirror, int port, string projectsDir, bool buildNow,
                                     Action<string> log, DockerOptions options = null) {
        using (AcquireLocalServiceLock())
            ConfigureDockerLocked(roles, mirror, port, projectsDir, buildNow, log, options: options);
    }

    static void RestoreBuildPreferences(Dictionary<string,object> previous, DockerOptions options, ref int port,
                                        ref string mirror, ref string projectsDir) {
        if (port == 0) port = previous.ContainsKey("port") ? SavedPort(previous) : (int)DefaultUserPort();
        if (mirror == null && previous.ContainsKey("mirror")) mirror = Convert.ToString(previous["mirror"]);
        if (projectsDir == null && previous.ContainsKey("projectsDir")) projectsDir = Convert.ToString(previous["projectsDir"]);
        if (options.Python == null) options.Python = SelectedHostPython(previous);
    }

    static void ConfigureDockerLocked(List<string> roles, string mirror, int port, string projectsDir, bool buildNow,
                                      Action<string> log, List<string> pending = null, Dictionary<string, object> prior = null,
                                      DockerOptions options = null) {
        // Automatic rebuilds must keep the saved preference even during a one-launch override.
        CheckPendingPythonReinstall();
        if (prior != null) port = SavedPort(prior);
        string savedPath = Path.Combine(stateDir, "setup-profile.json");
        var previous = prior ?? (File.Exists(savedPath) ? ReadJson(savedPath) : new Dictionary<string, object>());
        if (options == null) options = new DockerOptions { Python = SelectedHostPython(previous) };
        if (options.FromSource) RestoreBuildPreferences(previous, options, ref port, ref mirror, ref projectsDir);
        GuardRunningConfiguration("local-docker", port, IsLoopbackPortListening);
        if (roles == null) roles = options.FromSource ? CanonicalRoles.ToList() : NormalizeRoles(null, previous);
        if (options.Importing && !buildNow) throw new IOException("请立即导入环境包或取消选择。");
        if (options.Hindsight && !options.FromSource)
            throw new ArgumentException("请先选择从零构建全部镜像。");
        if (options.FromSource) {
            if (!buildNow || options.Importing || (roles != null && !roles.SequenceEqual(CanonicalRoles)))
                throw new ArgumentException("从零构建需要立即准备全部四项镜像，不能与导入、部分组件或延后构建同时使用。");
            if (HostPython(options.Python, allowBundled:true) == null) throw new IOException(MissingHostPython);
        }
        var manifest = ReadJson(Path.Combine(root, "components.json"));
        string version = Convert.ToString(manifest["version"]);
        string commit = Convert.ToString(manifest["applicationCommit"]);
        string wheelName = Convert.ToString(manifest["wheel"]);
        string expectedWheelSha = Convert.ToString(manifest["wheelSHA256"]);
        string wheelPath = Path.Combine(root, wheelName);
        if (!File.Exists(wheelPath) || Digest(wheelPath) != expectedWheelSha)
            throw new InvalidDataException("内置运行轮子摘要校验不符: " + wheelName);

        string mKey = String.IsNullOrWhiteSpace(mirror) ? "official" : mirror.Trim().ToLowerInvariant();
        if (!Mirrors.ContainsKey(mKey)) throw new ArgumentException("不支持的镜像源配置: " + mirror);
        if (options.FromSource) {
            VerifyHelper(manifest, Setup, "localSetupSHA256");
            VerifyHelper(manifest, Path.Combine(root, "installation_check.py"), "installationCheckSHA256");
        }

        string projectRoot = Path.GetFullPath(String.IsNullOrWhiteSpace(projectsDir) ? DefaultProjectsDir() : projectsDir);

        Action save = () => {
            Directory.CreateDirectory(stateDir);
            string localDistDir = buildNow ? ResolveStaticDist() : null;
            string hostPairDir = buildNow ? TryEnsureHostPairMount(options.Python, log) : null;
            if (buildNow) GuardHostPair(previous, options.FromSource, hostPairDir);
            string composePath = Path.Combine(stateDir, "compose.active.json");
            var composeObj = BuildLocalComposeObject(roles, version, port, localDistDir, hostPairDir);
            var imageTags = new Dictionary<string, string>();
            foreach (string r in roles) imageTags[r] = DockerTag(r, version);

            var profile = new Dictionary<string, object> {
                { "schemaVersion", 1 },
                { "mode", "local-docker" },
                { "version", version },
                { "applicationCommit", commit },
                { "wheelSHA256", expectedWheelSha },
                { "roles", roles },
                { "mirror", mKey },
                { "port", port },
                { "composeFile", composePath },
                { "projectsDir", projectRoot },
                { "imagesBuilt", buildNow },
                { "imageTags", imageTags },
                { "localDistDir", localDistDir ?? "" },
                { "hostPairDir", hostPairDir ?? "" },
                { "hostPython", options.Python ?? "" },
                { "configuredAt", DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ") }
            };
            if (prior != null)
                foreach (var entry in prior)
                    if (!profile.ContainsKey(entry.Key)) profile.Add(entry.Key, entry.Value);
            if (options.FromSource || RequiresHostPair(previous)) profile["requireHostPair"] = true;
            if (options.Hindsight) profile["hindsightImage"] = manifest["hindsightImage"];
            else if (previous.ContainsKey("hindsightImage")) profile["hindsightImage"] = previous["hindsightImage"];
            ComposeMatches(composePath, composeObj, previous);
            CommitDockerConfiguration(composePath, composeObj, profile);
        };
        if (buildNow) {
            string dockerBin = FindDocker(true);
            string endpoint = VerifyLocalDockerEngine(dockerBin);
            if (options.Importing) {
                if (log != null) log("正在校验环境包并导入缺少的镜像，已有镜像不会被替换。");
                ImportEnvironment(options, manifest, roles, dockerBin, endpoint);
            }
            if (pending == null) {
                pending = DockerBuildPlan(previous, manifest, roles,
                    tag => DockerLabels(dockerBin, endpoint, tag), options.FromSource);
            }
            if (options.Importing && pending.Count != 0)
                throw new IOException("环境包中的镜像未通过本机版本核对，已停止，未启动联网构建。");
            if (log != null) log("已复用 " + (roles.Count - pending.Count) + " 个镜像，需要构建 " +
                (pending.Count + (options.Hindsight ? 1 : 0)) + " 个。");
            var staged = new Dictionary<string, string>();
            try {
                var builds = LocalImageBuilds(pending, manifest, Mirrors[mKey], options).ToList();
                Action<string> phase = options.Phase ?? log;
                foreach (var build in builds) {
                    if (phase != null) phase(String.Format("正在构建 {0} / {1}  ·  {2}", staged.Count+1, builds.Count, build.Tag));
                    RunDocker(dockerBin, endpoint, null, null, false, log, build.Arguments);
                    staged.Add(build.Tag, build.Candidate);
                    if (!DockerLabels(dockerBin, endpoint, build.Candidate).EndsWith("|" + build.Digest, StringComparison.Ordinal))
                        throw new IOException("新镜像校验失败，已保留原有配置。");
                }
                if (phase != null) phase("正在核对镜像、配置宿主连接");
                CommitDockerTags(staged, cmd => RunDocker(dockerBin, endpoint, null, null, false, null, cmd), save);
            } finally {
                if (staged.Count != 0)
                    RunDocker(dockerBin, endpoint, null, null, true, null, new[] { "image", "rm" }.Concat(staged.Values).ToArray());
            }
        } else {
            save();
        }
    }

    static string PreferredLocalPython(Dictionary<string, object> profile = null) {
        if (profile != null && SavedMode(profile) == "local-python" && profile.ContainsKey("basePython")) {
            string saved = Convert.ToString(profile["basePython"]);
            if (!String.IsNullOrWhiteSpace(saved)) return saved;
        }
        return Environment.GetEnvironmentVariable("SCIAUTO_PYTHON") ?? "";
    }

    sealed class PythonEnvironmentConflict : IOException {
        internal readonly string RecoveryId;
        internal PythonEnvironmentConflict(string message, string id) : base(message) { RecoveryId = id; }
    }

    static PythonEnvironmentConflict ParsePythonConflict(string output) {
        // The serializer tolerates duplicate keys, so require exactly three string fields first.
        const string field = @"""(?:error|message|recoveryId)""\s*:\s*""(?:[^""\\\p{Cc}]|\\(?:[""\\/bfnrt]|u[0-9a-fA-F]{4}))*""";
        if (output.Length > 4096 || output.IndexOfAny(new[] { '\r', '\n' }) >= 0 ||
            !Regex.IsMatch(output, @"\A\{\s*" + field + @"(?:\s*,\s*" + field + @"){2}\s*\}\z")) return null;
        try {
            var data = new JavaScriptSerializer().Deserialize<Dictionary<string, string>>(output);
            if (data.Count != 3 || data["error"] != "environment_conflict") return null;
            string id = data["recoveryId"], reason = data["message"];
            if (!Regex.IsMatch(id, @"\A[0-9a-f]{64}\z") || String.IsNullOrWhiteSpace(reason) ||
                reason.Length > 300 || reason.Any(Char.IsControl) || reason.Contains(id)) return null;
            return new PythonEnvironmentConflict(reason, id);
        } catch (ArgumentException) { return null; }
        catch (InvalidOperationException) { return null; }
    }

    static string RecoverySummary(string output) {
        var failure = new IOException("无法核对恢复后的项目目录和端口，请检查已保存的配置再启动。");
        Dictionary<string, object> result;
        try { result = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(output); }
        catch (ArgumentException) { throw failure; }
        catch (InvalidOperationException) { throw failure; }
        var profile = ReadJson(Path.Combine(stateDir, "setup-profile.json"));
        object projects, port;
        if (result == null || !result.TryGetValue("projectsDir", out projects) ||
            String.IsNullOrWhiteSpace(projects as string) || !result.TryGetValue("port", out port) ||
            !(port is int) || (int)port < 1 || (int)port > 65535 ||
            SavedMode(profile) != "local-python" || !profile.ContainsKey("projectsDir") ||
            !Equals(profile["projectsDir"], projects) || !profile.ContainsKey("port") ||
            !Equals(profile["port"], port)) throw failure;
        return "已启用新的 Python 环境，原环境已保留。\n\n项目目录  " + projects + "\n配置端口  " + port;
    }

    static bool ConfigureLocalPython(string pythonExe, int port, string projectsDir, Action<string> log,
                                     Func<string, bool> confirmRecovery = null, Action<string> recovered = null) {
        var previous = GuardRunningConfiguration("local-python", port, IsLoopbackPortListening);
        if (port == 0) port = LaunchPort(previous);
        if (projectsDir == null && previous.ContainsKey("projectsDir")) projectsDir = Convert.ToString(previous["projectsDir"]);
        if (String.IsNullOrWhiteSpace(pythonExe)) {
            // Quiet setup has no download consent. Reuse the selected interpreter
            // or verify and prepare the offline archive before host discovery.
            pythonExe = HostPython(PreferredLocalPython(previous), allowBundled: true);
            if (pythonExe == null) throw new IOException("未找到 Python 3.11+。请用 --python 指定解释器、使用离线安装包或打开图形向导下载专用版。");
        }
        if (!File.Exists(pythonExe)) throw new FileNotFoundException("指定的 Python 解释器不存在: " + pythonExe);

        string proj = Path.GetFullPath(String.IsNullOrWhiteSpace(projectsDir) ? DefaultProjectsDir() : projectsDir);
        var cmdArgs = new[] {
            "--runtime", root,
            "--mode", "local-python",
            "--python", pythonExe,
            "--port", port.ToString(),
            "--projects-dir", proj
        };
        if (log != null) log("正在使用本机 Python 离线配置虚拟环境并安装内置组件...");
        try {
            RunPythonSetup(pythonExe, "configure", "本机 Python 环境配置失败", cmdArgs);
        } catch (PythonEnvironmentConflict conflict) {
            if (confirmRecovery == null)
                throw new IOException(conflict.Message + "请打开环境配置向导确认是否新建环境。");
            if (!confirmRecovery(conflict.Message)) return false;
            GuardRunningConfiguration("local-python", port, IsLoopbackPortListening);
            if (log != null) log("正在新建独立的 Python 环境，保留原环境…");
            string result = RunPythonSetup(pythonExe, "configure", "新建 Python 环境失败",
                cmdArgs.Concat(new[] { "--recover-environment", conflict.RecoveryId }).ToArray());
            string summary = RecoverySummary(result);
            if (recovered != null) recovered(summary);
        }
        if (log != null) log("本机 Python 虚拟环境离线配置完成。");
        return true;
    }

    static string ConfiguredPython(Dictionary<string, object> profile, string failure) {
        string python = profile.ContainsKey("venvPython") ? Convert.ToString(profile["venvPython"]) : null;
        if (!File.Exists(python) && profile.ContainsKey("basePython")) python = Convert.ToString(profile["basePython"]);
        if (!File.Exists(python)) throw new IOException(failure + "。请检查已配置的 Python 解释器是否可用。");
        return python;
    }

    static string RunPythonSetup(string python, string operation, string failure, string[] options = null, int? port = null) {
        var args = new[] { "-IB", "-X", "utf8", Setup, operation, "--state", stateDir }
            .Concat(options ?? new string[0]);
        return RunPythonTool(python, args, operation, failure, port);
    }

    static string RunPythonTool(string python, IEnumerable<string> args, string operation, string failure, int? port) {
        var info = new ProcessStartInfo(python, String.Join(" ", args.Select(Quote))) {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        if (operation == "ensure-host-pair") info.EnvironmentVariables["SCIAUTO_PYTHON"] = python;
        // A Windows venv launcher may outlive its parent. Expire consent before
        // the desktop's timeout, including the time needed to drain the server.
        if (operation == "stop-for-update")
            info.EnvironmentVariables["SCIAUTO_UPDATE_EXPIRY"] =
                DateTimeOffset.UtcNow.AddSeconds(12).ToUnixTimeSeconds().ToString(System.Globalization.CultureInfo.InvariantCulture);
        if (port.HasValue) info.EnvironmentVariables["SCIAUTO_WEB_PORT"] = port.Value.ToString();
        using (var p = Process.Start(info)) {
            var errors = p.StandardError.ReadToEndAsync();
            var output = p.StandardOutput.ReadToEndAsync();
            int limit = operation == "ensure-host-pair" ? 45000 : operation == "stop-host-pair" ? 8000 :
                        operation == "acceptance" ? 370000 :
                        operation == "check-stop-for-update" || operation == "stop-for-update" ? 30000 : 0;
            if (limit > 0 && !p.WaitForExit(limit)) {
                try { p.Kill(); } catch (InvalidOperationException) { }
                throw new IOException(failure);
            }
            p.WaitForExit();
            string stdout = output.GetAwaiter().GetResult().Trim();
            string stderr = errors.GetAwaiter().GetResult().Trim();
            if (p.ExitCode != 0) {
                if (operation == "acceptance") throw new IOException(InstallationFailure(stdout));
                if (operation == "configure" && p.ExitCode == 23 && stderr.Length == 0) {
                    var conflict = ParsePythonConflict(stdout);
                    if (conflict != null) throw conflict;
                    throw new IOException(failure + "。无法确认能否安全新建环境，请检查本机环境后重试。");
                }
                string detail = stderr.Length == 0 && operation != "configure" ? stdout : stderr;
                detail = detail.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries).LastOrDefault();
                if ((operation == "configure" || operation == "start-python") && detail != null) {
                    detail = Regex.Replace(detail.Trim(), @"^(?:ValueError|RuntimeError|OSError):\s*", "");
                    if (detail.Length > 300 || detail.Any(Char.IsControl) ||
                        Regex.IsMatch(detail, @"^(?:Traceback|File |[\{\[])|recoveryId|[a-fA-F0-9]{64}")) detail = null;
                }
                throw new IOException(failure + "。" + (String.IsNullOrEmpty(detail) ? "退出码 " + p.ExitCode : detail));
            }
            return stdout;
        }
    }

    static Panel CreateStudioCardPanel(Point location, Size size) {
        var panel = new Panel {
            Location = location,
            Size = size,
            BackColor = Color.FromArgb(33, 33, 33),
            Tag = "studio-mode-card"
        };
        panel.Paint += (s, e) => {
            using (var pen = new Pen(Color.FromArgb(56, 56, 56), 1)) {
                e.Graphics.DrawRectangle(pen, 0, 0, panel.Width - 1, panel.Height - 1);
            }
        };
        return panel;
    }

    static string WaitTime(TimeSpan duration) {
        return String.Format("已用时间  {0:00}:{1:00}", (long)duration.TotalMinutes, duration.Seconds);
    }

    [DllImport("user32.dll", EntryPoint="SystemParametersInfoW")]
    static extern bool MotionPreference(uint action, uint param, out int enabled, uint flags);

    // A single rotating trace conveys activity, never a fabricated percentage.
    sealed class ActivityMark : Control {
        readonly System.Windows.Forms.Timer frames = new System.Windows.Forms.Timer { Interval = 40 };
        readonly Stopwatch clock = new Stopwatch();
        internal ActivityMark(int size) {
            Size = new Size(size,size);
            DoubleBuffered = true;
            TabStop = false;
            BackColor = Color.FromArgb(23,23,23);
            AccessibleRole = AccessibleRole.ProgressBar;
            AccessibleName = "正在处理";
            frames.Tick += (s,e) => {
                var window = FindForm();
                if (window != null && window.WindowState != FormWindowState.Minimized) Invalidate();
            };
        }

        protected override void OnVisibleChanged(EventArgs e) {
            base.OnVisibleChanged(e);
            int enabled;
            frames.Enabled = Visible && !SystemInformation.HighContrast && SystemInformation.UIEffectsEnabled
                && MotionPreference(0x1042u, 0, out enabled, 0) && enabled != 0; // SPI_GETCLIENTAREAANIMATION
            if (frames.Enabled) clock.Restart(); else clock.Reset();
        }

        protected override void OnPaint(PaintEventArgs e) {
            var g = e.Graphics;
            g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            g.TranslateTransform(Width/2f,Height/2f);
            g.ScaleTransform(Width/48f,Height/48f);
            Color accent = SystemInformation.HighContrast ? Color.White : Color.FromArgb(144,219,205);
            using (var trace = new Pen(Color.FromArgb(88,107,108),1.6f))
            using (var sweep = new Pen(accent,2.4f))
            using (var dot = new SolidBrush(accent)) {
                g.FillEllipse(Brushes.White,-3,-3,6,6);
                g.RotateTransform((float)(clock.Elapsed.TotalSeconds % 2.4 * 150) - 30);
                sweep.StartCap = sweep.EndCap = System.Drawing.Drawing2D.LineCap.Round;
                g.DrawEllipse(trace,-19,-13,38,26);
                g.DrawArc(sweep,-19,-13,38,26,295,65);
                g.FillEllipse(dot,15.5f,-3.5f,7,7);
                g.RotateTransform(90);
                g.DrawEllipse(trace,-19,-13,38,26);
                g.FillEllipse(Brushes.White,-21.5f,-2.5f,5,5);
            }
        }

        protected override void Dispose(bool disposing) {
            if (disposing) frames.Dispose();
            base.Dispose(disposing);
        }
    }

    static Button CreateStudioFlatButton(string text, Point location, Size size, bool primary) {
        var btn = new Button {
            Text = text,
            Location = location,
            Size = size,
            FlatStyle = FlatStyle.Flat,
            BackColor = primary ? Color.FromArgb(250, 250, 250) : Color.FromArgb(36, 36, 36),
            ForeColor = primary ? Color.FromArgb(23, 23, 23) : Color.FromArgb(250, 250, 250),
            Cursor = Cursors.Hand,
            Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular)
        };
        btn.FlatAppearance.BorderSize = primary ? 0 : 1;
        if (!primary) btn.FlatAppearance.BorderColor = Color.FromArgb(84, 84, 84);
        btn.FlatAppearance.MouseOverBackColor = primary ? Color.Gainsboro : Color.FromArgb(56, 56, 56);
        return btn;
    }

    static void BindPythonDiscovery(Form form, RadioButton mode, ComboBox picker, Button refresh,
                                    bool autoDiscover, Action<string> log) {
        CancellationTokenSource pending = null;
        Action cancel = () => {
            if (pending != null) pending.Cancel();
            pending = null;
        };
        EventHandler scan = async (sender, args) => {
            if (!form.Visible || !mode.Checked || pending != null) return;
            using (var request = new CancellationTokenSource()) {
                pending = request;
                refresh.Enabled = false;
                bool edited = false;
                EventHandler onEdit = (s, e) => edited = true;
                picker.TextChanged += onEdit;
                log("正在查找 Python 解释器…");
                try {
                    var choices = await Task.Run(() => DiscoverHostPythons(request.Token).ToArray());
                    if (request.IsCancellationRequested || form.IsDisposed || !mode.Checked || !mode.Enabled) return;
                    string selected = picker.Text;
                    if (autoDiscover && !edited && String.IsNullOrEmpty(selected)) selected = choices.FirstOrDefault() ?? "";
                    picker.BeginUpdate();
                    try {
                        picker.Items.Clear();
                        picker.Items.AddRange(choices);
                        picker.Text = selected;
                    } finally {
                        picker.EndUpdate();
                    }
                    log(ManagedPython.IsArchive(selected) ? "已选择本地 Python 压缩包" :
                        !String.IsNullOrWhiteSpace(selected) ? "已选择 Python 解释器" :
                        choices.Length == 0 ? "未检测到 Python，可直接配置专用版" : "可选择解释器或使用专用版");
                } catch (OperationCanceledException) {
                    // Switching modes or closing the wizard cancels the remaining probes.
                } catch (Exception error) {
                    if (!request.IsCancellationRequested && !form.IsDisposed) log("解释器检查失败，可手动选择路径。" + error.Message);
                } finally {
                    picker.TextChanged -= onEdit;
                    if (pending == request) {
                        pending = null;
                        if (!refresh.IsDisposed) refresh.Enabled = true;
                    }
                }
            }
        };
        // A blank field means "use dedicated Python". With an offline runtime,
        // probe host interpreters only on Refresh and leave that choice intact.
        if (autoDiscover) form.Shown += scan;
        refresh.Click += scan;
        mode.CheckedChanged += (s, e) => {
            if (!mode.Checked) cancel();
            else if (autoDiscover) scan(s, e);
        };
        mode.EnabledChanged += (s, e) => {
            if (!mode.Enabled) { cancel(); refresh.Enabled = true; }
        };
        form.FormClosed += (s, e) => cancel();
        form.Disposed += (s, e) => cancel();
    }

    enum SetupResult { Cancelled, Saved, Configured, Busy, Unavailable, Installed, Restart, Error, Opened, Compared, Exported }

    sealed class ComponentChoice : CheckBox {
        protected override void OnPaint(PaintEventArgs e) {
            // The default disabled Windows caption is nearly black on a dark panel.
            if (Enabled || SystemInformation.HighContrast) { base.OnPaint(e); return; }
            var state = Checked ? System.Windows.Forms.VisualStyles.CheckBoxState.CheckedDisabled :
                                  System.Windows.Forms.VisualStyles.CheckBoxState.UncheckedDisabled;
            var size = CheckBoxRenderer.GetGlyphSize(e.Graphics,state);
            CheckBoxRenderer.DrawCheckBox(e.Graphics,new Point(0,(Height-size.Height)/2),state);
            int indent = size.Width+4;
            if (Width > indent) TextRenderer.DrawText(e.Graphics,Text,Font,new Rectangle(indent,0,Width-indent,Height),
                Color.FromArgb(181,181,181),TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine |
                TextFormatFlags.NoPrefix | TextFormatFlags.EndEllipsis);
        }
    }

    static readonly Dictionary<string, string> EnvironmentTargets = new Dictionary<string, string>(StringComparer.Ordinal) {
        { "python", "pythonPath" }, { "r", "dockerScience" }, { "docker", "modeDocker" },
        { "docker-build", "dockerFromSource" },
        { "tex_typst", "dockerTypesetter" }, { "container_sidecars", "dockerPaper" }
    };

    const string LoopbackTarget = "loopback";
    const string ScienceTarget = "science-components";

    // The page may request a native dialog. It cannot supply a path, port, rule or repair action.
    static bool TryEnvironmentTarget(Dictionary<string, object> message, out string id) {
        id = null;
        object target, type, request;
        if (message.Count != 3 || !message.TryGetValue("type", out type) ||
            !message.TryGetValue("reqId", out request) || String.IsNullOrWhiteSpace(request as string) ||
            !message.TryGetValue("id", out target) || !(target is string)) return false;
        id = (string)target;
        if ((type as string) == "install-dependency") return Packages.ContainsKey(id);
        return (type as string) == "configure-environment" &&
            (id == LoopbackTarget || id == ScienceTarget || EnvironmentTargets.ContainsKey(id));
    }

    static bool ConfirmPythonRecovery(Form form, string reason) {
        if (form.InvokeRequired)
            return (bool)form.Invoke(new Func<Form, string, bool>(ConfirmPythonRecovery), form, reason);
        return MessageBox.Show(form, reason + "\n\n将在本机状态目录新建独立 Python 环境，保留原环境、原项目目录和端口配置。" +
            "本次修改的目录和端口不会应用。\n\n是否继续？",
            "新建独立 Python 环境", MessageBoxButtons.OKCancel, MessageBoxIcon.Question,
            MessageBoxDefaultButton.Button2) == DialogResult.OK;
    }

    static Form CreateStudioWizardForm(Action<SetupResult> onConfigured, string target = null) {
        uint defaultPort = DefaultUserPort();
        string defaultProj = DefaultProjectsDir();

        string existingMode = "local-python";
        var existingRoles = new HashSet<string>(target == null ? CanonicalRoles : new[] { "workbench" });
        string existingMirror = "official";
        string existingPy = PreferredLocalPython();
        string existingHostPy = "";
        string profilePath = Path.Combine(stateDir, "setup-profile.json");
        if (File.Exists(profilePath)) {
            try {
                var prof = ReadJson(profilePath);
                string savedMode = SavedMode(prof);
                if (savedMode.Length > 0) existingMode = savedMode;
                if (prof.ContainsKey("port")) defaultPort = Convert.ToUInt32(prof["port"]);
                if (prof.ContainsKey("projectsDir")) defaultProj = Convert.ToString(prof["projectsDir"]);
                if (prof.ContainsKey("mirror")) existingMirror = Convert.ToString(prof["mirror"]);
                existingPy = PreferredLocalPython(prof);
                existingHostPy = SelectedHostPython(prof);
                if (prof.ContainsKey("roles") || savedMode == "local-docker")
                    existingRoles = new HashSet<string>(NormalizeRoles(null, prof));
            } catch { }
        }

        Color canvas = Color.FromArgb(23, 23, 23);
        Color field = Color.FromArgb(36, 36, 36);
        Color line = Color.FromArgb(56, 56, 56);
        Color ink = Color.FromArgb(250, 250, 250);
        Color muted = Color.FromArgb(181, 181, 181);
        Color warning = Color.FromArgb(252, 165, 165);
        var form = new Form {
            Text = "SCIAuto · 工作台设置", Icon = LoadAppIcon(), StartPosition = FormStartPosition.CenterScreen,
            FormBorderStyle = FormBorderStyle.FixedDialog, MaximizeBox = false, AutoScaleMode = AutoScaleMode.None,
            Font = new Font("Microsoft YaHei UI", 10), BackColor = canvas, ForeColor = ink
        };
        form.HandleCreated += (s, e) => ApplyImmersiveTitleBar(form.Handle, true);
        var tips = new ToolTip { AutoPopDelay = 15000, InitialDelay = 400 };
        form.Disposed += (s, e) => tips.Dispose();

        // Work in 96-DPI units. Reserve the action row even when the body needs to scroll.
        float scale;
        using (var g = Graphics.FromHwnd(IntPtr.Zero)) scale = g.DpiX / 96f;
        Func<int, int> px = n => (int)Math.Round(n * scale);
        Func<int, int, int, int, Rectangle> box = (x, y, w, h) => new Rectangle(px(x), px(y), px(w), px(h));
        Rectangle screen = Screen.FromPoint(Cursor.Position).WorkingArea;
        int width = Math.Max(482, Math.Min(660, (int)(screen.Width / scale) - 66));
        int panelWidth = width - 52;
        int fieldWidth = panelWidth - 36;
        var body = new Panel { Name = "setupBody", Dock = DockStyle.Fill, AutoScroll = true };
        var footer = new Panel { Name = "setupActions", Dock = DockStyle.Bottom, Height = px(76) };
        form.Controls.Add(body);
        form.Controls.Add(footer);
        Func<string, Rectangle, Color, Label> label = (text, bounds, color) => new Label {
            Text = text, Bounds = bounds, ForeColor = color, TextAlign = ContentAlignment.MiddleLeft,
            AutoEllipsis = true, UseMnemonic = false
        };
        Func<string, string, Rectangle, bool, Button> button = (name, text, bounds, primary) => {
            var control = CreateStudioFlatButton(text, bounds.Location, bounds.Size, primary);
            control.Name = name;
            return control;
        };
        var title = label("配置本地工作台", box(26, 15, panelWidth, 36), ink);
        title.Font = new Font(form.Font.FontFamily, 16, FontStyle.Bold);
        var motion = new ActivityMark(px(38)) { Name="setupMotion", Location=new Point(px(26),px(14)), Visible=false };
        body.Controls.Add(motion);
        var intro = label("", box(26, 52, panelWidth, 23), muted);
        intro.Name = "setupIntro";
        var modes = new Panel { Name = "runtimeMode", AccessibleName = "运行方式",
            Bounds = box(26, 91, panelWidth, 42), BackColor = field };
        Func<string, string, int, RadioButton> mode = (name, text, x) => {
            var option = new RadioButton {
                Name = name, Text = text, Bounds = box(x, 3, panelWidth / 2 - 5, 36),
                Appearance = Appearance.Button, FlatStyle = FlatStyle.Flat, TextAlign = ContentAlignment.MiddleCenter,
                BackColor = field, ForeColor = muted, UseVisualStyleBackColor = false, Cursor = Cursors.Hand
            };
            option.FlatAppearance.BorderSize = 0;
            option.FlatAppearance.CheckedBackColor = line;
            option.FlatAppearance.MouseOverBackColor = Color.FromArgb(47, 47, 47);
            modes.Controls.Add(option);
            return option;
        };
        var rbPython = mode("modePython", "本机 Python", 3);
        var rbDocker = mode("modeDocker", "Docker 容器", panelWidth / 2 + 2);
        rbPython.Checked = target == null ? existingMode == "local-python" : target == "python";
        rbDocker.Checked = !rbPython.Checked;
        body.Controls.AddRange(new Control[] { title, intro, modes });

        var pyPanel = CreateStudioCardPanel(new Point(px(26), px(145)), new Size(px(panelWidth), px(127)));
        pyPanel.Name = "pythonSettings";
        var pyCombo = new ComboBox {
            Name = "pythonPath", AccessibleName = "Python 解释器路径", Text = existingPy,
            Bounds = box(18, 40, fieldWidth - 160, 30), DropDownStyle = ComboBoxStyle.DropDown,
            BackColor = field, ForeColor = ink, FlatStyle = FlatStyle.Flat
        };
        pyCombo.TextChanged += (s, e) => tips.SetToolTip(pyCombo, pyCombo.Text);
        tips.SetToolTip(pyCombo, pyCombo.Text);
        pyCombo.DropDown += (s, e) => {
            int widest = pyCombo.Items.Cast<string>().Select(path => TextRenderer.MeasureText(path, pyCombo.Font).Width)
                .DefaultIfEmpty(0).Max();
            pyCombo.DropDownWidth = Math.Max(pyCombo.Width, Math.Min(px(fieldWidth), widest + px(32)));
        };
        var pyRefresh = button("pythonRefresh", "刷新", box(panelWidth - 170, 37, 72, 31), false);
        var pyBrowse = button("pythonBrowse", "浏览…", box(panelWidth - 90, 37, 72, 31), false);
        pyBrowse.Click += (s, e) => {
            using (var dlg = new OpenFileDialog { Filter = "Python 解释器或官方运行时|python.exe;*.zip|所有文件 (*.*)|*.*" }) {
                if (dlg.ShowDialog(form) == DialogResult.OK) pyCombo.Text = dlg.FileName;
            }
        };
        bool offline = ManagedPython.Bundled(root);
        if (ManagedPython.IsManaged(stateDir, existingPy) &&
            !ManagedPython.Ready(existingPy)) pyCombo.Text = "";
        var pyHint = label("", box(18, 73, fieldWidth, 43), muted);
        pyHint.Name = "pythonHint";
        var managed = button("pythonManaged", "使用专用版", box(panelWidth - 128, 80, 110, 31), false);
        managed.Click += (s, e) => { pyCombo.SelectedIndex = -1; pyCombo.Text = ""; };
        pyPanel.Controls.AddRange(new Control[] {
            label("Python 解释器或官方 ZIP", box(18, 10, fieldWidth, 24), ink), pyCombo, pyRefresh, pyBrowse, pyHint, managed
        });

        const int dockerHeight = 355;
        var dockerPanel = CreateStudioCardPanel(new Point(px(26), px(145)), new Size(px(panelWidth), px(dockerHeight)));
        dockerPanel.Name = "dockerSettings";
        Func<string, string, int, bool, CheckBox> check = (name, text, y, selected) => new ComponentChoice {
            Name = name, Text = text, Bounds = box(18, y, fieldWidth, 26), Checked = selected, ForeColor = ink
        };
        var cbWb = check("dockerWorkbench", "", 11, true);
        cbWb.AccessibleName = "科研工作台（必选）";
        cbWb.Width = px(17);
        cbWb.Enabled = false;
        var cbPaper = check("dockerPaper", "文献检索与引文审计（未选时使用本机进程）", 40, existingRoles.Contains("paper"));
        var cbSci = check("dockerScience", "离线计算沙箱（NumPy、SciPy、Matplotlib 和 R）", 69, existingRoles.Contains("science"));
        var cbTs = check("dockerTypesetter", "论文排版（XeLaTeX、LuaLaTeX、Typst 等）", 98, existingRoles.Contains("typesetter"));
        var selectAll = button("dockerAll", "完整科研环境", box(panelWidth - 144, 8, 126, 30), false);
        selectAll.Click += (s,e) => { cbPaper.Checked = cbSci.Checked = cbTs.Checked = true; };
        var sourceBuild = check("dockerFromSource", "从零构建全部四项镜像（不复用构建缓存）", 130, false);
        var hindsight = check("dockerHindsight", "同时在本机构建记忆镜像", 159, false);
        var downloadMemory = button("downloadMemory", "下载 SCIAutoMemory…", box(panelWidth - 208, 157, 190, 30), false);
        hindsight.Width = px(fieldWidth - 200);
        hindsight.Enabled = false;
        tips.SetToolTip(sourceBuild, "按本机安装包提供的配方构建。需联网下载基础层与依赖，不清空现有镜像缓存。");
        tips.SetToolTip(hindsight, "额外构建 SCIAutoMemory 镜像。不会读取记忆、更改已有容器或启动服务。");
        tips.SetToolTip(downloadMemory, "仅下载并校验 SCIAutoMemory 镜像，无需重建工作台。");
        var mirrorCombo = new ComboBox {
            Name = "buildMirror", AccessibleName = "构建软件源", Bounds = box(114, 194, panelWidth - 132, 30),
            DropDownStyle = ComboBoxStyle.DropDownList, BackColor = field, ForeColor = ink, FlatStyle = FlatStyle.Flat,
            DrawMode = DrawMode.OwnerDrawFixed, ItemHeight = px(23)
        };
        DrawItemEventHandler drawChoice = (s, e) => {
            if (e.Index < 0) return;
            var combo = (ComboBox)s;
            bool highlight = (e.State & (DrawItemState.Selected | DrawItemState.ComboBoxEdit)) == DrawItemState.Selected;
            using (var brush = new SolidBrush(highlight ? line : field)) e.Graphics.FillRectangle(brush, e.Bounds);
            TextRenderer.DrawText(e.Graphics, combo.GetItemText(combo.Items[e.Index]), e.Font,
                Rectangle.Inflate(e.Bounds, -px(4), 0), ink, StudioMenu.TextFlags);
            e.DrawFocusRectangle();
        };
        mirrorCombo.DrawItem += drawChoice;
        var mirrorKeys = new[] { "official", "tuna", "ustc" };
        foreach (string mk in mirrorKeys) mirrorCombo.Items.Add(Mirrors[mk][2]);
        mirrorCombo.SelectedIndex = Math.Max(0, Array.IndexOf(mirrorKeys, existingMirror));
        var sourceLabel = label("构建软件源", box(18, 194, 92, 26), muted);
        var proofName = new TextBox { Name = "dockerBundleVerification", AccessibleName = "独立校验文件",
            Bounds = box(114, 194, panelWidth - 222, 30), BackColor = field, ForeColor = ink,
            ReadOnly = true, Visible = false };
        var proofBrowse = button("dockerVerificationBrowse", "选择…", box(panelWidth - 98, 191, 80, 31), false);
        proofBrowse.AccessibleName = "选择独立校验文件";
        proofBrowse.Visible = false;
        string proofFile = null, proofHash = null;
        var host = new ComboBox { Name = "dockerPython", AccessibleName = "宿主模型连接使用的 Python 3.11+",
            Bounds = box(114, 235, panelWidth - 222, 30), DropDownStyle = ComboBoxStyle.DropDownList,
            DrawMode = DrawMode.OwnerDrawFixed, ItemHeight = px(23),
            BackColor = field, ForeColor = ink, FlatStyle = FlatStyle.Flat };
        host.DrawItem += drawChoice;
        bool bundledHost = offline || ManagedPython.Ready(ManagedPython.Executable(stateDir));
        host.Items.Add(bundledHost ? "自动使用内置 Python " + ManagedPython.Version : "自动检测 Python 3.11+（可选）");
        if (!bundledHost) host.Items.Add("下载专用 Python（python.org，约 30 MB）");
        host.SelectedIndex = 0;
        Action<string> chooseHost = path => {
            if (String.IsNullOrWhiteSpace(path)) return;
            if (!host.Items.Contains(path)) host.Items.Add(path);
            host.SelectedItem = path;
        };
        if (!ManagedPython.IsManaged(stateDir, existingHostPy) || !bundledHost)
            chooseHost(existingHostPy);
        var hostBrowse = button("dockerPythonBrowse", "浏览…", box(panelWidth - 98, 232, 80, 31), false);
        hostBrowse.Click += (s, e) => {
            using (var dlg = new OpenFileDialog { Filter = "宿主 Python 解释器或官方运行时|python.exe;*.zip" }) {
                if (dlg.ShowDialog(form) == DialogResult.OK) chooseHost(dlg.FileName);
            }
        };
        var prerequisites = label("", box(18, 266, fieldWidth, 46), muted);
        prerequisites.Name = "dockerPrerequisites";
        var bundle = button("dockerBundle", "导入环境包…", box(panelWidth - 144, 313, 126, 30), false);
        string bundleDir = null;
        var cbBuildNow = check("buildNow", "保存后立即准备所选组件", 315, true);
        cbBuildNow.Width = px(fieldWidth - 138);
        dockerPanel.Controls.AddRange(new Control[] { cbWb,
            label("科研工作台（必选）", box(36, 11, fieldWidth - 156, 26), muted),
            cbPaper, cbSci, cbTs, selectAll, sourceBuild, hindsight, downloadMemory, sourceLabel, mirrorCombo,
            proofName, proofBrowse, cbBuildNow, bundle,
            label("宿主连接", box(18, 235, 92, 26), muted), host, hostBrowse, prerequisites });
        body.Controls.AddRange(new Control[] { pyPanel, dockerPanel });

        var common = CreateStudioCardPanel(Point.Empty, new Size(px(panelWidth), px(103)));
        common.Name = "projectSettings";
        var projectLabel = label("项目目录", box(18, 15, 92, 27), muted);
        var dockerStorage = label("Docker 数据卷（容器内 /data/projects）", box(114, 15, panelWidth - 132, 27), ink);
        dockerStorage.Name = "dockerStorage";
        tips.SetToolTip(dockerStorage, "项目保存在本机 Docker 数据卷中，可从工作台管理。");
        var projText = new TextBox {
            Name = "projectPath", AccessibleName = "项目目录", Text = defaultProj, Bounds = box(114, 16, panelWidth - 212, 28),
            BackColor = field, ForeColor = ink, BorderStyle = BorderStyle.FixedSingle
        };
        tips.SetToolTip(projText, projText.Text);
        projText.TextChanged += (s, e) => tips.SetToolTip(projText, projText.Text);
        var projBrowse = button("projectBrowse", "选择…", box(panelWidth - 90, 13, 72, 31), false);
        projBrowse.Click += (s, e) => {
            using (var fbd = new FolderBrowserDialog { SelectedPath = projText.Text }) {
                if (fbd.ShowDialog(form) == DialogResult.OK) projText.Text = fbd.SelectedPath;
            }
        };
        var portNum = new NumericUpDown {
            Name = "servicePort", AccessibleName = "本地服务端口", Minimum = 1024, Maximum = 65535,
            Value = Math.Min(65535u, Math.Max(1024u, defaultPort)), Bounds = box(114, 60, 106, 28),
            BackColor = field, ForeColor = ink, BorderStyle = BorderStyle.FixedSingle
        };
        var portLabel = label("服务端口", box(18, 59, 92, 27), muted);
        var portHint = label("可用范围 1024 – 65535", box(235, 59, panelWidth - 253, 27), muted);
        portNum.AccessibleName = "本地服务端口，范围 1024 至 65535";
        common.Controls.AddRange(new Control[] { projectLabel, dockerStorage, projText, projBrowse, portLabel, portNum, portHint });
        body.Controls.Add(common);

        var logBox = new TextBox {
            Name = "setupLog", AccessibleName = "配置日志", Size = new Size(px(panelWidth), px(94)), Visible = false,
            Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, BorderStyle = BorderStyle.FixedSingle,
            BackColor = field, ForeColor = muted
        };
        body.Controls.Add(logBox);
        var status = label("", box(26, 7, width - 284, 28), muted);
        status.Name = "setupStatus";
        var elapsed = label("", box(26, 36, width - 284, 26), muted);
        elapsed.Name = "setupElapsed";
        elapsed.Visible = false;
        var logToggle = button("setupDetails", "查看日志", box(26, 36, 84, 28), false);
        logToggle.FlatAppearance.BorderSize = 0;
        logToggle.BackColor = canvas;
        logToggle.TextAlign = ContentAlignment.MiddleLeft;
        logToggle.ForeColor = muted;
        var diagnostics = button("setupLoopback", "本机连接诊断", box(114, 36, 112, 28), false);
        diagnostics.FlatAppearance.BorderSize = 0;
        diagnostics.BackColor = canvas;
        diagnostics.ForeColor = muted;
        tips.SetToolTip(diagnostics, "检查工作台与 CC Switch 的本机连接。修复前会单独确认。");
        string pendingReinstall=PendingReinstall();
        var withdraw=button("setupWithdraw","撤销重建",box(228,36,92,28),false);
        withdraw.FlatAppearance.BorderSize=0;
        withdraw.BackColor=canvas;
        withdraw.ForeColor=ink;
        withdraw.Visible=pendingReinstall!=null;
        tips.SetToolTip(withdraw,"撤销卸载时登记的新建 Python 环境请求，保留原配置和环境。");
        if (pendingReinstall!=null && width<580) {
            logToggle.Bounds=box(6,36,60,28);
            logToggle.Text="日志";
            diagnostics.Bounds=box(66,36,74,28);
            diagnostics.Text="连接诊断";
            withdraw.Bounds=box(140,36,88,28);
        }
        var btnApply = button("setupApply", "保存并配置", box(width - 154, 19, 128, 38), true);
        var btnCancel = button("setupCancel", "取消", box(width - 250, 19, 84, 38), false);
        var progressBar = new ProgressBar {
            Name = "setupProgress", Dock = DockStyle.Top, Height = px(3), Visible = false
        };
        footer.Controls.AddRange(new Control[] { status, elapsed, logToggle, diagnostics, withdraw, btnCancel, btnApply, progressBar });
        footer.Paint += (s, e) => { using (var pen = new Pen(line)) e.Graphics.DrawLine(pen, 0, 0, footer.Width, 0); };
        form.CancelButton = btnCancel;
        // Escape also cancels an active transfer. Closing the dialog is handled explicitly below.
        btnCancel.DialogResult = DialogResult.None;
        bool busy = false, expanded = false;
        Action layout = () => {
            body.SuspendLayout();
            body.AutoScrollPosition = Point.Empty;
            int maxHeight = screen.Height - SystemInformation.CaptionHeight - px(32);
            bool compact = rbPython.Checked && maxHeight < px(479);
            bool shortHeader = compact && target == null;
            bool shortDocker = rbDocker.Checked && maxHeight < px(707) && width >= 615;
            title.Bounds = shortDocker ? box(26,8,182,36) : box(26,15,panelWidth,36);
            intro.Bounds = shortDocker ? box(218,4,panelWidth-192,45) : box(26,52,panelWidth,23);
            intro.Visible = !shortHeader;
            modes.Top = px(shortHeader || shortDocker ? 52 : 91);
            int pyTop = shortHeader ? 102 : 145;
            pyPanel.Top = px(pyTop);
            pyPanel.Height = px(compact ? 119 : 127);
            int dockerTop = shortDocker ? 102 : 145;
            dockerPanel.Top = px(dockerTop);
            int commonTop = rbPython.Checked ? pyTop + (compact ? 127 : 139) : dockerTop + dockerHeight + 12;
            common.Location = new Point(px(26), px(commonTop));
            int commonHeight = shortDocker ? 56 : 103;
            common.Height = px(commonHeight);
            dockerStorage.Width = px(shortDocker ? panelWidth-324 : panelWidth-132);
            portLabel.Bounds = shortDocker ? box(panelWidth-202,14,78,27) : box(18,59,92,27);
            portNum.Location = shortDocker ? new Point(px(panelWidth-124),px(15)) : new Point(px(114),px(60));
            portHint.Visible = !shortDocker;
            logBox.Location = new Point(px(26), px(commonTop + commonHeight + 12));
            logBox.Visible = expanded;
            int height = commonTop + commonHeight + (shortDocker ? 12 : 16) + (expanded ? 106 : 0);
            int actual = Math.Min(px(height + 76), maxHeight);
            bool scroll = actual < px(height + 76);
            form.ClientSize = new Size(Math.Min(screen.Width - px(24), px(width) + (scroll ? SystemInformation.VerticalScrollBarWidth : 0)), actual);
            btnApply.Left = form.ClientSize.Width - px(154);
            btnCancel.Left = form.ClientSize.Width - px(250);
            status.Width = Math.Max(px(75), btnCancel.Left - px(36));
            body.AutoScrollMinSize = new Size(0, px(height));
            body.ResumeLayout(true);
            if (form.Visible && form.Bottom > screen.Bottom) form.Top = Math.Max(screen.Top, screen.Bottom - form.Height);
            if (expanded) body.ScrollControlIntoView(logBox);
        };
        Action<string, bool> showStatus = (message, error) => {
            status.Text = message;
            status.ForeColor = error ? warning : muted;
            tips.SetToolTip(status, message);
        };
        bool localOffer = offline, retryDownload = false;
        Action refreshPythonOffer = () => {
            if (busy || !rbPython.Checked) return;
            bool selected = !String.IsNullOrWhiteSpace(pyCombo.Text);
            bool zip = ManagedPython.IsArchive(pyCombo.Text);
            bool ready = ManagedPython.Ready(ManagedPython.Executable(stateDir));
            localOffer = offline || ready;
            managed.Visible = selected;
            pyHint.Width = px(fieldWidth - (selected ? 120 : 0));
            pyHint.Text = zip ? (ready ? "将复用已配置的专用 Python " + ManagedPython.Version + "。" :
                "仅接受 " + ManagedPython.ArchiveName + "，校验通过后离线配置。") :
                selected ? "使用 Python 3.11 或更高版本，支持离线配置。" :
                (localOffer ? "离线配置 Python " : "从 python.org 下载 Python ") + ManagedPython.Version +
                (localOffer ? "。按「刷新」可查找本机解释器。" : "（约 30 MB）。") + "专用版不改系统 PATH。";
            tips.SetToolTip(pyHint, pyHint.Text);
            btnApply.Text = zip && !ready ? "校验并配置" : selected ? "保存并配置" :
                localOffer ? "一键配置" : retryDownload ? "重试下载" : "下载并配置";
            btnApply.Enabled = pyRefresh.Enabled;
            showStatus(zip ? "已选择本地 Python 压缩包" : selected ? "已选择 Python 解释器" : "可直接配置专用 Python", false);
        };
        Func<bool> downloadHost = () => !bundledHost && host.SelectedIndex == 1;
        Func<string> selectedPython = () => rbPython.Checked ? pyCombo.Text.Trim() :
            host.SelectedIndex == 0 || downloadHost() ? "" : host.Text;
        withdraw.Click += (s, e) => {
            if (busy || pendingReinstall==null) return;
            if (MessageBox.Show(form,"撤销卸载时登记的 Python 重建请求？\n\n保留原环境、项目和配置。若原环境有冲突，配置时仍需处理。",
                "撤销重建", MessageBoxButtons.OKCancel, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2)
                !=DialogResult.OK) return;
            try {
                WithdrawReinstall(pendingReinstall);
                pendingReinstall=null;
                withdraw.Visible=false;
                showStatus("已撤销重建，原配置和环境已保留。",false);
            } catch (Exception ex) { showStatus(ex.Message,true); }
        };
        diagnostics.Click += (s, e) => {
            if (busy) return;
            var selected = selectedPython();
            bool present = Regex.IsMatch(selected, @"\A[A-Za-z]:[\\/].*\.exe\z", RegexOptions.IgnoreCase) && File.Exists(selected);
            LoopbackDialog.Open(form, stateDir, present ? selected : null);
        };
        Action syncModeUi = () => {
            bool python = rbPython.Checked;
            intro.Text = python ? "基础工作台可离线配置。科研库按项目另配，完整环境可选 Docker。" :
                "请先启动本机 Docker Desktop，使用 Linux x64 容器与 Compose。";
            if (target != null) {
                bool switching = python != (existingMode == "local-python");
                string hint = python ? "请选择本机 Python 解释器。" :
                    target == "r" ? "使用 R 需勾选离线计算沙箱。" :
                    target == "tex_typst" ? "勾选排版沙箱可使用 XeLaTeX。" : "请核对需要的沙箱组件。";
                intro.Text = (switching ? "停止服务后可切换至" + (python ? "本机 Python。" : " Docker 容器。") : "") + hint;
            }
            rbPython.ForeColor = python ? ink : muted;
            rbDocker.ForeColor = python ? muted : ink;
            pyPanel.Visible = pyPanel.Enabled = python;
            dockerPanel.Visible = dockerPanel.Enabled = !python;
            projectLabel.Text = python ? "项目目录" : "项目存储";
            projText.Visible = projBrowse.Visible = python;
            dockerStorage.Visible = !python;
            if (python) refreshPythonOffer();
            else {
                bool importing = bundleDir != null;
                downloadMemory.Enabled = !importing && !hindsight.Checked;
                prerequisites.Text = importing ? "请选择通过独立可信渠道取得的校验文件。只补缺失镜像，不联网构建。" :
                    sourceBuild.Checked ? (hindsight.Checked ? "含 SCIAutoMemory，需额外下载依赖。" : "") +
                    "联网下载基础层和依赖。首次启动用宿主 Python 验收工作台和配对。" :
                    "首次构建需要联网，也可导入同版环境包。连接本机模型需宿主 Python。";
                tips.SetToolTip(prerequisites, prerequisites.Text);
                tips.SetToolTip(host, host.Text);
                btnApply.Enabled = !importing || proofFile != null;
                btnApply.Text = sourceBuild.Checked ? (downloadHost() ? "下载并构建" : "从零构建") :
                    downloadHost() ? (importing ? "下载并导入" : "下载并配置") :
                    importing ? "校验并导入" : cbBuildNow.Checked ? "保存并配置" : "保存设置";
                showStatus(importing ? bundleDir : downloadHost() ? "将从 python.org 下载专用版" :
                    sourceBuild.Checked ? (hindsight.Checked ? "构建 5 项镜像，记忆保持原设置" : "按安装包配方在本机构建 4 项镜像") :
                    cbBuildNow.Checked ? "复用已有镜像，仅补齐所选组件" : "下次打开工作台时构建", false);
            }
            layout();
        };
        rbPython.CheckedChanged += (s, e) => { if (rbPython.Checked) syncModeUi(); };
        rbDocker.CheckedChanged += (s, e) => { if (rbDocker.Checked) syncModeUi(); };
        cbBuildNow.CheckedChanged += (s, e) => syncModeUi();
        host.SelectedIndexChanged += (s,e) => syncModeUi();
        var fullSelection = new[] { cbPaper, cbSci, cbTs, cbBuildNow };
        bool[] priorSelection = null;
        sourceBuild.CheckedChanged += (s,e) => {
            bool full = sourceBuild.Checked;
            if (full) priorSelection = fullSelection.Select(choice => choice.Checked).ToArray();
            for (int i=0; i<fullSelection.Length; ++i) {
                fullSelection[i].Checked = full || priorSelection[i];
                fullSelection[i].Enabled = !full;
            }
            if (!full) hindsight.Checked = false;
            hindsight.Enabled = full;
            bundle.Visible = selectAll.Visible = !full;
            bundle.Enabled = selectAll.Enabled = !full;
            syncModeUi();
        };
        hindsight.CheckedChanged += (s,e) => syncModeUi();
        bool priorBuild = true;
        proofBrowse.Click += (s,e) => {
            if (bundleDir == null) return;
            using (var file = new OpenFileDialog { Title = "请选择由可信渠道单独提供的环境校验文件",
                    Filter = "环境校验文件|*.environment-trust.json|JSON 文件|*.json", RestoreDirectory = true }) {
                if (file.ShowDialog(form) != DialogResult.OK) return;
                try {
                    string independent = IndependentProof(ScienceLocalPath(bundleDir, true), file.FileName);
                    if (new FileInfo(independent).Length > 2048) throw new InvalidDataException();
                    proofHash = Digest(independent);
                    proofFile = independent;
                    proofName.Text = Path.GetFileName(independent);
                    tips.SetToolTip(proofName, independent);
                    syncModeUi();
                } catch (Exception) {
                    proofFile = proofHash = null;
                    proofName.Clear();
                    tips.SetToolTip(proofName, "");
                    syncModeUi();
                    showStatus("请从环境包目录外选择独立校验文件", true);
                }
            }
        };
        bundle.Click += (s,e) => {
            bool selecting = bundleDir == null;
            if (selecting) {
                using (var file = new OpenFileDialog { Filter = "科研环境清单|environment-lock.json", RestoreDirectory = true }) {
                    if (file.ShowDialog(form) != DialogResult.OK) return;
                    try {
                        if (!String.Equals(Path.GetFileName(file.FileName), "environment-lock.json", StringComparison.OrdinalIgnoreCase))
                            throw new InvalidDataException();
                        bundleDir = Path.GetDirectoryName(ScienceLocalPath(file.FileName, false));
                    } catch (Exception) {
                        showStatus("请选择本机环境包中的 environment-lock.json", true);
                        return;
                    }
                }
                priorBuild = cbBuildNow.Checked;
            } else bundleDir = null;
            mirrorCombo.Visible = cbBuildNow.Enabled = sourceBuild.Enabled = !selecting;
            proofName.Visible = proofBrowse.Visible = selecting;
            proofFile = proofHash = null;
            proofName.Clear();
            tips.SetToolTip(proofName, "");
            sourceLabel.Text = selecting ? "校验文件" : "构建软件源";
            bundle.Text = selecting ? "取消导入" : "导入环境包…";
            cbBuildNow.Checked = selecting || priorBuild;
            syncModeUi();
            if (selecting) proofBrowse.Focus();
        };
        logToggle.Click += (s, e) => {
            expanded = !expanded;
            logToggle.Text = expanded ? "收起日志" : "查看日志";
            layout();
        };
        sourceBuild.Checked = target == "docker-build";
        syncModeUi();
        if (target != null) {
            var fieldControl = body.Controls.Find(EnvironmentTargets[target], true).Single();
            if (fieldControl is CheckBox) fieldControl.BackColor = line;
            form.Shown += (s, e) => {
                body.ScrollControlIntoView(fieldControl);
                fieldControl.Select();
            };
        }
        Action<string> appendLog = lineText => {
            if (form.IsDisposed || !form.IsHandleCreated) return;
            Action append = () => {
                if (logBox.IsDisposed) return;
                logBox.AppendText(lineText + Environment.NewLine);
                logBox.ScrollToCaret();
            };
            if (form.InvokeRequired) form.BeginInvoke(append); else append();
        };
        // A preview has no completion callback and must not probe the user's interpreters.
        if (onConfigured != null) BindPythonDiscovery(form, rbPython, pyCombo, pyRefresh, !bundledHost, message => {
            if (busy || !rbPython.Checked) return;
            appendLog(message);
            showStatus(message, false);
        });
        pyCombo.TextChanged += (s, e) => refreshPythonOffer();
        pyRefresh.EnabledChanged += (s, e) => {
            if (!busy && rbPython.Checked) btnApply.Enabled = pyRefresh.Enabled;
        };
        var watch = new Stopwatch();
        var ticker = new System.Windows.Forms.Timer { Interval = 1000 };
        string phase = "";
        Action updateWait = () => {
            elapsed.Text = WaitTime(watch.Elapsed);
            motion.AccessibleName = phase;
            showStatus(phase, false);
        };
        Action<bool> showProgress = running => {
            body.SuspendLayout();
            body.AutoScrollPosition = Point.Empty;
            modes.Visible = common.Visible = btnCancel.Visible = btnApply.Visible = logToggle.Visible = diagnostics.Visible = !running;
            withdraw.Visible = !running && pendingReinstall!=null;
            pyPanel.Visible = !running && rbPython.Checked;
            dockerPanel.Visible = !running && rbDocker.Checked;
            elapsed.Visible = motion.Visible = running;
            progressBar.Visible = false;
            title.Bounds = running ? box(76,15,panelWidth-50,36) : box(26,15,panelWidth,36);
            title.Text = running ? "正在配置本地工作台" : "配置本地工作台";
            if (running) {
                body.AutoScrollMinSize = Size.Empty;
                intro.Visible = false;
                status.Width = px(panelWidth);
                logBox.Bounds = box(26, 66, panelWidth, Math.Max(76, (int)(body.Height / scale) - 86));
                logBox.Visible = true;
                logBox.ScrollToCaret();
            } else {
                logBox.Height = px(94);
                layout();
            }
            body.ResumeLayout(true);
        };
        ticker.Tick += (s, e) => updateWait();
        form.Disposed += (s, e) => ticker.Dispose();
        Action<string> report = message => {
            appendLog(message);
            if (!form.IsDisposed && form.IsHandleCreated) form.BeginInvoke(new Action(() => {
                if (!busy || status.IsDisposed) return;
                phase = message;
                updateWait();
            }));
        };
        form.FormClosing += (s, e) => {
            if (busy && e.CloseReason == CloseReason.UserClosing) e.Cancel = true;
        };
        CancellationTokenSource download = null;
        Func<CancellationTokenSource, IProgress<int>> transfer = request => new Progress<int>(percent => {
            if (request != download || request.IsCancellationRequested || form.IsDisposed) return;
            if (percent == 100) {
                btnCancel.Visible = false;
                progressBar.Visible = false;
                return;
            }
            progressBar.Visible = true;
            progressBar.Style = ProgressBarStyle.Continuous;
            progressBar.Value = percent;
            phase = "正在下载 Python " + ManagedPython.Version + " · " + percent + "%";
            updateWait();
        });
        btnCancel.Click += (s, e) => {
            if (download != null) {
                btnCancel.Enabled = false;
                download.Cancel();
                return;
            }
            if (busy) return;
            form.DialogResult = DialogResult.Cancel;
            form.Close();
        };
        Action restoreWizard = () => {
            busy = false;
            ticker.Stop();
            showProgress(false);
            progressBar.Style = ProgressBarStyle.Blocks;
            modes.Enabled = common.Enabled = btnApply.Enabled = btnCancel.Enabled = true;
            syncModeUi();
        };
        EventHandler apply = async (s, e) => {
            if (busy) return;
            bool memoryOnly = s == downloadMemory;
            bool usePy = rbPython.Checked;
            bool fetch = !usePy && downloadHost();
            if (memoryOnly && (usePy || !downloadMemory.Enabled || !ConfirmMemoryDownload(form, fetch))) return;
            string chosenPy = selectedPython();
            string archive = ManagedPython.IsArchive(chosenPy) ? chosenPy : null;
            bool prepare = archive != null || (chosenPy.Length == 0 && (usePy || bundledHost || fetch));
            bool localOnly = archive != null || (usePy ? localOffer : !fetch);
            int chosenPort = (int)portNum.Value;
            // In Docker mode this setting only remembers the previous Python projects directory.
            string chosenProj = usePy ? projText.Text.Trim() : defaultProj;
            bool buildNow = cbBuildNow.Checked;
            string chosenMirror = mirrorKeys[Math.Max(0, mirrorCombo.SelectedIndex)];
            var roles = new List<string> { "workbench" };
            if (cbPaper.Checked) roles.Add("paper");
            if (cbSci.Checked) roles.Add("science");
            if (cbTs.Checked) roles.Add("typesetter");
            var options = new DockerOptions { Bundle = bundleDir, VerificationFile = proofFile,
                VerificationFileHash = proofHash, Phase = report,
                FromSource = !usePy && sourceBuild.Checked, Hindsight = !usePy && hindsight.Checked };
            if (!memoryOnly && options.FromSource) {
                string details = "将在本机从零构建工作台、文献、计算与排版镜像。" +
                    (options.Hindsight ? "\n另建 SCIAutoMemory 镜像，不启动服务或访问记忆。" : "") +
                    "\n\n将联网下载基础层和依赖，可能需要数 GB。构建不会清空已有缓存。" +
                    (fetch ? "\n将从 python.org 下载 SCIAuto 专用 Python。" : "") +
                    "\n镜像校验后更新本机标签，首次启动时运行合成数据验收。";
                if (MessageBox.Show(form, details, "在本机构建镜像", MessageBoxButtons.OKCancel,
                                    MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.OK) return;
            }
            if (!usePy && options.Importing) {
                if (String.IsNullOrEmpty(options.VerificationFile)) {
                    showStatus("请选择独立校验文件", true);
                    proofBrowse.Focus();
                    return;
                }
                string question = "请确认校验文件由导出者通过独立可信渠道提供。\n\n环境包  " + bundleDir +
                    "\n校验文件  " + options.VerificationFile +
                    "\n\n将核验并导入所选镜像，不替换已有镜像。";
                if (MessageBox.Show(form, question, "确认导入科研环境", MessageBoxButtons.OKCancel,
                                    MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.OK) return;
            }
            busy = true;
            modes.Enabled = common.Enabled = pyPanel.Enabled = dockerPanel.Enabled = false;
            btnApply.Enabled = btnCancel.Enabled = false;
            showProgress(true);
            if (memoryOnly) title.Text = "正在导入 SCIAutoMemory";
            phase = usePy ? "正在准备 Python 环境…" : options.Importing ? "正在校验并导入环境包…" :
                memoryOnly ? "正在准备记忆镜像…" : buildNow ? "正在准备容器…" : "正在保存设置…";
            watch.Restart();
            ticker.Start();
            updateWait();
            try {
                if (prepare) {
                    using (var request = new CancellationTokenSource()) {
                        if (!localOnly) {
                            download = request;
                            btnCancel.Text = "取消下载";
                            btnCancel.Left = btnApply.Right - btnCancel.Width;
                            btnCancel.Visible = btnCancel.Enabled = true;
                            status.Width = btnCancel.Left - px(36);
                        }
                        try {
                            var percent = localOnly ? null : transfer(request);
                            chosenPy = await Task.Run(() => {
                                if (!memoryOnly) GuardRunningConfiguration(usePy ? "local-python" : "local-docker", chosenPort, IsLoopbackPortListening);
                                return ManagedPython.Prepare(root, stateDir, report, localOnly, archive, request.Token, percent);
                            });
                            request.Token.ThrowIfCancellationRequested();
                        } finally {
                            download = null;
                            btnCancel.Visible = false;
                            btnCancel.Text = "取消";
                        }
                    }
                }
                if (memoryOnly) {
                    report("正在下载、校验并导入 SCIAutoMemory 镜像…");
                    await Task.Run(() => DownloadMemory(chosenPy));
                    if (form.IsDisposed) return;
                    restoreWizard();
                    appendLog("已核验镜像  " + MemoryImage);
                    showStatus("记忆镜像已导入，未启动服务", false);
                    MessageBox.Show(form, "SCIAutoMemory 镜像已导入本机 Docker。\n" + MemoryImage +
                        "\n\n请按部署说明启动服务，再到「研究记忆」中选择是否启用。工作台配置保持不变。",
                        "SCIAutoMemory", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    return;
                }
                string recoverySummary = null;
                bool configured = await Task.Run(() => {
                    if (usePy) {
                        return ConfigureLocalPython(chosenPy, chosenPort, chosenProj, report,
                            reason => ConfirmPythonRecovery(form, reason), summary => recoverySummary = summary);
                    }
                    options.Python = chosenPy;
                    ConfigureLocalDocker(roles, chosenMirror, chosenPort, chosenProj, buildNow, appendLog, options);
                    return true;
                });
                if (form.IsDisposed) return;
                if (!configured) {
                    restoreWizard();
                    appendLog("已取消新建环境，原环境和配置保持不变。");
                    showStatus("已取消，可重新配置", false);
                    return;
                }
                busy = false;
                if (recoverySummary != null)
                    MessageBox.Show(form, recoverySummary, "SCIAuto 环境配置", MessageBoxButtons.OK,
                        MessageBoxIcon.Information);
                if (!usePy && buildNow && (options.Importing || hostPairWarning != null)) {
                    string summary = options.Importing ? "所选镜像已经通过版本校验，可启动工作台。\n" : "";
                    MessageBox.Show(form, summary + (hostPairWarning ?? "宿主配对服务已就绪。"),
                        "SCIAuto 环境配置", MessageBoxButtons.OK,
                        hostPairWarning == null ? MessageBoxIcon.Information : MessageBoxIcon.Warning);
                }
                if (onConfigured != null) onConfigured(usePy || buildNow ? SetupResult.Configured : SetupResult.Saved);
                form.DialogResult = DialogResult.OK;
                form.Close();
            } catch (Exception ex) {
                if (form.IsDisposed) return;
                retryDownload = ex is ManagedPython.DownloadFailure;
                restoreWizard();
                if (ex is OperationCanceledException) {
                    appendLog("已取消下载，设置未更改。");
                    showStatus("下载已取消，可重新配置", false);
                    return;
                }
                if (ex is ActiveServiceException) {
                    showStatus("服务运行中，设置未更改", true);
                    MessageBox.Show(form, ex.Message, "工作台设置", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    return;
                }
                appendLog((memoryOnly ? "记忆镜像导入失败  " : "配置失败  ") + ex.Message);
                showStatus(memoryOnly ? "记忆镜像导入失败，请查看日志" :
                    retryDownload ? "下载中断，可重试或选择本地 ZIP" : "配置失败，请查看日志后重试", true);
                if (!expanded) logToggle.PerformClick();
            }
        };
        btnApply.Click += apply;
        downloadMemory.Click += apply;
        return form;
    }

    static SetupResult ShowSetupWizardDialog(string target = null, IWin32Window owner = null) {
        if (target == LoopbackTarget)
            return LoopbackDialog.Open(owner, stateDir, null) ? SetupResult.Configured : SetupResult.Cancelled;
        if (target == ScienceTarget) {
            using (var form = new ScienceDialog()) {
                form.ShowDialog(owner);
                return form.Result;
            }
        }
        var result = SetupResult.Cancelled;
        using (var form = CreateStudioWizardForm(value => result = value, target)) {
            form.ShowDialog(owner);
            return result;
        }
    }

    internal static Icon LoadAppIcon() {
        string baseDir = !String.IsNullOrEmpty(root) ? root : AppDomain.CurrentDomain.BaseDirectory;
        string icoPath = Path.Combine(baseDir, "SCIAutoTray.ico");
        if (File.Exists(icoPath)) {
            try { return new Icon(icoPath); } catch { }
        }
        try {
            string selfExe = System.Reflection.Assembly.GetExecutingAssembly().Location;
            if (!String.IsNullOrEmpty(selfExe) && File.Exists(selfExe)) {
                Icon extracted = Icon.ExtractAssociatedIcon(selfExe);
                if (extracted != null) return extracted;
            }
        } catch { }
        return (Icon)SystemIcons.Application.Clone();
    }

    internal static string BuildRoutedUrl(Uri baseUrl, string routePath) {
        if (baseUrl == null) return "";
        if (String.IsNullOrEmpty(routePath) || routePath == "/") return baseUrl.AbsoluteUri;
        string cleanRoute = routePath.StartsWith("/") ? routePath : ("/" + routePath);
        return String.Format("{0}://{1}:{2}{3}{4}", baseUrl.Scheme, baseUrl.Host, baseUrl.Port, cleanRoute, baseUrl.Fragment);
    }

    internal static void OpenBrowserRoute(Uri baseUrl, string routePath) {
        string target = BuildRoutedUrl(baseUrl, routePath);
        if (!String.IsNullOrEmpty(target)) {
            Process.Start(new ProcessStartInfo(target) { UseShellExecute = true });
        }
    }

    internal static string FormatTrayTooltip() {
        int port;
        string mode;
        ReadLocalEndpoint(out port, out mode);
        return String.Format("SCIAuto · {0} :{1}", mode, port);
    }

    internal static string ResolveConfiguredProjectsDir() {
        string profilePath = Path.Combine(stateDir, "setup-profile.json");
        if (File.Exists(profilePath)) {
            try {
                var prof = ReadJson(profilePath);
                if (prof.ContainsKey("mode") && Equals(prof["mode"], "local-docker")) return null;
                if (prof.ContainsKey("projectsDir")) {
                    string p = Convert.ToString(prof["projectsDir"]);
                    if (!String.IsNullOrWhiteSpace(p)) return p;
                }
            } catch { }
        }
        return DefaultProjectsDir();
    }

    sealed class StudioTrayColorTable : ProfessionalColorTable {
        public override Color ToolStripDropDownBackground { get { return StudioMenu.Background; } }
        public override Color MenuBorder { get { return SystemInformation.HighContrast ? SystemColors.MenuText : Color.FromArgb(64,64,64); } }
        public override Color MenuItemBorder { get { return StudioMenu.Selected; } }
        public override Color MenuItemSelected { get { return StudioMenu.Selected; } }
        public override Color MenuItemSelectedGradientBegin { get { return StudioMenu.Selected; } }
        public override Color MenuItemSelectedGradientEnd { get { return StudioMenu.Selected; } }
        public override Color SeparatorDark { get { return MenuBorder; } }
        public override Color SeparatorLight { get { return Color.Transparent; } }
    }

    static string ReadLocalEndpoint(out int port, out string modeLabel) {
        string mode = "";
        modeLabel = "未配置";
        port = (int)DefaultUserPort();
        string profilePath = Path.Combine(stateDir, "setup-profile.json");
        if (File.Exists(profilePath)) {
            try {
                var prof = ReadJson(profilePath);
                mode = prof.ContainsKey("mode") ? Convert.ToString(prof["mode"]) : "";
                modeLabel = mode == "local-python" ? "Python" : (mode == "local-docker" ? "Docker" : "就绪");
                if (prof.ContainsKey("port")) port = Convert.ToInt32(prof["port"]);
            } catch { }
        }
        string envPort = Environment.GetEnvironmentVariable("SCIAUTO_WEB_PORT");
        int parsedEnvPort;
        if (!String.IsNullOrEmpty(envPort) && Int32.TryParse(envPort, out parsedEnvPort) && parsedEnvPort >= 1024 && parsedEnvPort <= 65535) {
            port = parsedEnvPort;
        }
        return mode;
    }

    internal static void OpenLogsDirectory() {
        string dir = !String.IsNullOrEmpty(stateDir)
            ? stateDir
            : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SCIAuto", "state");
        Directory.CreateDirectory(dir);
        Process.Start(new ProcessStartInfo(dir) { UseShellExecute = true });
    }

    // Keep native menu navigation, dismissal and screen-edge placement. Only the rows are owner-drawn.
    static class StudioMenu {
        internal static readonly Color Background = SystemInformation.HighContrast ? SystemColors.Menu : Color.FromArgb(36,36,36);
        internal static readonly Color Ink = SystemInformation.HighContrast ? SystemColors.MenuText : Color.FromArgb(250,250,250);
        internal static readonly Color Muted = SystemInformation.HighContrast ? SystemColors.MenuText : Color.FromArgb(173,173,173);
        internal static readonly Color Selected = SystemInformation.HighContrast ? SystemColors.Highlight : Color.FromArgb(55,55,55);
        internal static readonly Color Danger = SystemInformation.HighContrast ? SystemColors.MenuText : Color.FromArgb(248,113,113);
        internal const TextFormatFlags TextFlags = TextFormatFlags.SingleLine | TextFormatFlags.VerticalCenter |
            TextFormatFlags.NoPadding | TextFormatFlags.NoPrefix | TextFormatFlags.EndEllipsis;

        internal static void Style(ToolStripDropDownMenu menu, Font font, int inset) {
            menu.Renderer = new ToolStripProfessionalRenderer(new StudioTrayColorTable()) { RoundedEdges = false };
            menu.BackColor = Background;
            menu.ForeColor = Ink;
            menu.Font = font;
            menu.Padding = new Padding(inset);
            menu.ShowImageMargin = false;
            menu.ShowCheckMargin = false;
            menu.ShowItemToolTips = false;
        }
    }

    sealed class TrayHeader : ToolStripLabel {
        readonly Icon logo = LoadAppIcon();
        readonly Font title, detail;
        readonly int unit;
        internal bool? Online { get; private set; }
        internal string Endpoint;

        internal TrayHeader(int width, int rowHeight) {
            unit = rowHeight;
            AutoSize = false;
            Size = new Size(width, unit * 3 / 2);
            Margin = Padding.Empty;
            title = CreateUiFont(10.5f, FontStyle.Bold);
            detail = new Font("Microsoft YaHei UI", 8.5f);
        }

        internal void UpdateService(bool? online, string mode, int port) {
            Online = online;
            Endpoint = mode + "  ·  " + port;
            Text = !online.HasValue ? "检查中" : online.Value ? "运行中" : "未启动";
            AccessibleName = "SCIAuto，" + Endpoint + "，" + PortStatus;
            if (IsLink) AccessibleName += "，打开健康诊断";
            Invalidate();
        }

        string PortStatus {
            get { return !Online.HasValue ? "检查中" : Online.Value ? "端口可达" : "端口不通"; }
        }

        protected override void OnPaint(PaintEventArgs e) {
            var g = e.Graphics;
            int left = unit / 4, side = unit * 8 / 9, x = left + side + unit / 3;
            g.DrawIcon(logo, new Rectangle(left, (Height - side) / 2, side, side));
            TextRenderer.DrawText(g, "SCIAuto", title, new Rectangle(x, unit / 6, Width - x, unit * 3 / 5),
                StudioMenu.Ink, StudioMenu.TextFlags);
            TextRenderer.DrawText(g, Endpoint, detail, new Rectangle(x, unit * 3 / 4, Width - x, unit / 2),
                StudioMenu.Muted, StudioMenu.TextFlags);
            int pad = unit / 2, dot = unit / 5;
            int label = TextRenderer.MeasureText(g, PortStatus, detail, new Size(Width, Height),
                TextFormatFlags.SingleLine | TextFormatFlags.NoPadding).Width;
            var status = new Rectangle(0, 0, Width - pad, Height);
            TextRenderer.DrawText(g, PortStatus, detail, status, StudioMenu.Ink, StudioMenu.TextFlags | TextFormatFlags.Right);
            g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            using (var brush = new SolidBrush(Online == true && !SystemInformation.HighContrast
                    ? Color.FromArgb(52,211,153) : StudioMenu.Muted))
                g.FillEllipse(brush, status.Right - label - dot * 2, (Height - dot) / 2, dot, dot);
        }

        protected override void Dispose(bool disposing) {
            if (disposing) { logo.Dispose(); title.Dispose(); detail.Dispose(); }
            base.Dispose(disposing);
        }
    }

    sealed class StudioMenuItem : ToolStripMenuItem {
        readonly string glyph, hint;
        readonly Font symbols;

        internal StudioMenuItem(string text, string icon, string note, Font icons, Size size, Action click) : base(text) {
            glyph = icon;
            hint = note;
            symbols = icons;
            AutoSize = false;
            Size = size;
            Margin = Padding.Empty;
            if (click != null) Click += (s, e) => click();
            if (!String.IsNullOrEmpty(hint)) AccessibleDescription = hint;
        }

        protected override void OnPaint(PaintEventArgs e) {
            var g = e.Graphics;
            int pad = Height / 2;
            bool active = Selected || Pressed;
            Color ink = active && SystemInformation.HighContrast ? SystemColors.HighlightText : ForeColor;
            Color subtle = active ? ink : StudioMenu.Muted;
            if (active) {
                int r = Height / 3, m = Height / 6;
                using (var path = new System.Drawing.Drawing2D.GraphicsPath())
                using (var brush = new SolidBrush(StudioMenu.Selected)) {
                    path.AddArc(m, 1, r, r, 180, 90);
                    path.AddArc(Width - r - m, 1, r, r, 270, 90);
                    path.AddArc(Width - r - m, Height - r - 1, r, r, 0, 90);
                    path.AddArc(m, Height - r - 1, r, r, 90, 90);
                    g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
                    g.FillPath(brush, path);
                }
            }
            int start = pad;
            if (glyph.Length != 0) {
                TextRenderer.DrawText(g, glyph, symbols, new Rectangle(pad, 0, Height / 2, Height),
                    ink == StudioMenu.Danger ? ink : subtle, StudioMenu.TextFlags | TextFormatFlags.HorizontalCenter);
                start += Height * 5 / 6;
            }
            var box = new Rectangle(start, 0, Width - start - pad, Height);
            TextRenderer.DrawText(g, Text, Font, box, ink, StudioMenu.TextFlags);
            if (HasDropDownItems) {
                int x = Width - pad - 4, y = Height / 2, step = Height / 9;
                using (var pen = new Pen(subtle, Math.Max(1.25f, Height / 24f))) {
                    g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
                    g.DrawLines(pen, new[] {new Point(x-step,y-step), new Point(x,y), new Point(x-step,y+step)});
                }
            } else if (!String.IsNullOrEmpty(hint))
                TextRenderer.DrawText(g, hint, Font, box, subtle, StudioMenu.TextFlags | TextFormatFlags.Right);
        }
    }

    internal static ContextMenuStrip BuildStudioTrayMenu(
        Action<string> onOpenRoute,
        Action onOpenProjectsDir,
        Action onOpenLogsDir,
        Action onReconfigure,
        Action onRestartBackend,
        Action onExitTrayOnly,
        Action onStopAndExit,
        Action onHealth = null
    ) {
        var menu = new ContextMenuStrip();
        var labels = new Font("Microsoft YaHei UI", 9.5f);
        var icons = new Font("Segoe MDL2 Assets", 11f);
        menu.Disposed += (s, e) => { labels.Dispose(); icons.Dispose(); };
        int row = Math.Max(36, labels.Height * 2);
        var size = new Size(row * 7, row);
        StudioMenu.Style(menu, labels, row / 6);
        menu.MaximumSize = menu.MinimumSize = new Size(size.Width, 0);
        var header = new TrayHeader(size.Width - 8, row);
        if (onHealth != null) {
            header.IsLink = true;
            header.ToolTipText = "健康诊断  Ctrl+Shift+H";
            header.Click += (s, e) => { menu.Close(); onHealth(); };
        }
        menu.Items.Add(header);
        menu.Items.Add(new ToolStripSeparator());
        // Never hold up the context menu while connecting to a stopped service.
        int generation = 0, port = 0;
        string mode = "";
        menu.Closed += (s, e) => ++generation;
        menu.Opened += async (s, e) => {
            int request = ++generation, targetPort = port;
            bool running = await Task.Run(() => IsLoopbackPortListening(targetPort));
            if (request == generation && !menu.IsDisposed) header.UpdateService(running, mode, port);
        };
        var small = new Size(row * 5, row);
        Func<string, string, string, StudioMenuItem> route = (label, glyph, path) =>
            new StudioMenuItem(label, glyph, null, icons, path == "/" || path == "/settings" ? size : small,
                () => onOpenRoute(path)) { Tag = path };
        menu.Items.Add(route("打开工作台", "\uE8A7", "/"));
        var workspaces = new StudioMenuItem("工作区", "\uECA5", null, icons, size, null);
        menu.Items.Add(workspaces);
        var nested = (ToolStripDropDownMenu)workspaces.DropDown;
        StudioMenu.Style(nested, labels, row / 6);
        nested.MaximumSize = nested.MinimumSize = new Size(small.Width, 0);
        var mission = route("总控与自动化", "\uE9D2", "/mission-control");
        nested.Items.Add(route("图像与矢量", "\uE91B", "/images"));
        nested.Items.Add(route("主机与终端", "\uE756", "/hosts"));
        nested.Items.Add(route("智能体", "\uE716", "/agents"));
        nested.Items.Add(route("技能", "\uE74C", "/skills"));
        nested.Items.Add(route("工作流", "\uE8FD", "/lab"));
        nested.Items.Add(route("文稿", "\uE8A5", "/manuscript"));
        var folder = new StudioMenuItem("项目目录", "\uE8B7", null, icons, size, onOpenProjectsDir);
        menu.Items.Add(folder);
        Action refreshProfile = () => {
            bool docker = ReadLocalEndpoint(out port, out mode) == "local-docker";
            header.UpdateService(null, mode, port);
            folder.Available = !docker;
            var target = docker ? menu : nested;
            if (mission.Owner == target) return;
            mission.Size = docker ? size : small;
            target.Items.Insert(docker ? menu.Items.IndexOf(folder) : 0, mission);
        };
        refreshProfile();
        menu.Opening += (s, e) => refreshProfile();
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add(route("设置", "\uE713", "/settings"));
        menu.Items.Add(new StudioMenuItem("运行环境…", "\uE90F", null, icons, size, onReconfigure));
        menu.Items.Add(new StudioMenuItem("运行日志", "\uE9D5", null, icons, size, onOpenLogsDir));
        menu.Items.Add(new StudioMenuItem("重启服务", "\uE72C", null, icons, size, onRestartBackend));
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add(new StudioMenuItem("退出桌面端", "\uE8BB", "保留服务", icons, size, onExitTrayOnly));
        menu.Items.Add(new StudioMenuItem("停止服务并退出", "\uE7E8", null, icons, size, onStopAndExit) { ForeColor = StudioMenu.Danger });
        return menu;
    }

    sealed partial class StudioDesktopWindow : Form {
        readonly WebView2 webView;
        readonly Panel statusOverlay;
        readonly Label statusLabel;
        readonly ActivityMark loading;
        readonly Button retryButton;
        readonly Button configureButton;
        readonly Button diagnosticsButton;
        readonly Button browserButton;
        readonly Button runtimeButton;
        readonly string boundsFilePath;
        string activeWebViewDataDir;
        readonly bool selfTestMode;
        readonly bool exitOnUserClose;
        readonly bool devToolsEnabled;
        CoreWebView2Environment webViewEnv;
        ContextMenuStrip editContextMenu;
        internal Func<string, SetupResult> ConfigureEnvironment { get; set; }
        internal Func<string, SetupResult> InstallDependency { get; set; }
        internal Action<Uri, Uri> SessionChanged { get; set; }
        internal Func<bool, bool> ConfirmDiscard { get; set; }
        bool checkingExit;
        Task<Uri> sessionCheck;
        readonly Stopwatch sessionClock = Stopwatch.StartNew();
        readonly CrashBudget crashBudget = new CrashBudget();
        LocalRecovery recovery;
        bool environmentPending;
        int documentGeneration;
        Task initTask;
        Uri currentBaseUrl;
        string currentRoute;
        string pendingNavigateUrl;
        Action retryCallback;
        Rectangle lastNormalBounds;
        bool isFullScreen;
        FormWindowState preFullScreenState;
        FormBorderStyle preFullScreenBorder;

        internal bool AllowPermanentClose { get; set; }
        internal bool ImmersiveDarkApplied { get; private set; }
        internal bool CoreWebView2Initialized { get; private set; }
        internal bool IsFullScreen { get { return isFullScreen; } }
        internal string RuntimeVersion { get; private set; }
        internal string ActiveWebViewDataDir { get { return activeWebViewDataDir; } }
        internal WebView2 WebViewControl { get { return webView; } }
        protected override bool ShowWithoutActivation { get { return selfTestMode; } }

        public StudioDesktopWindow(Icon sharedIcon, bool isSelfTest, bool closeExitsApp, bool enableDevTools = false) {
            selfTestMode = isSelfTest;
            exitOnUserClose = closeExitsApp;
            devToolsEnabled = enableDevTools;
            ConfirmDiscard = AskToDiscard;
            Text = "SCIAuto";
            BackColor = Color.FromArgb(23, 23, 23);
            ForeColor = Color.FromArgb(236, 236, 236);
            MinimumSize = new Size(960, 640);
            KeyPreview = true;
            Icon = sharedIcon != null ? (Icon)sharedIcon.Clone() : LoadAppIcon();
            boundsFilePath = Path.Combine(stateDir, "window-bounds.json");
            activeWebViewDataDir = ResolveWebViewDataDir(isSelfTest);
            var heartbeat = new System.Windows.Forms.Timer { Interval = 8000 };
            heartbeat.Tick += async (s,e) => {
                if ((recovery != null || (Visible && WindowState != FormWindowState.Minimized)) && !environmentPending &&
                    currentBaseUrl != null && currentBaseUrl.Fragment.Length > 1 && CoreWebView2Initialized)
                    await RefreshSessionAsync();
            };
            Disposed += (s,e) => heartbeat.Dispose();
            heartbeat.Start();

            ConfigureInitialBounds();

            webView = new WebView2 {
                Dock = DockStyle.Fill,
                DefaultBackgroundColor = Color.FromArgb(255, 23, 23, 23)
            };

            statusOverlay = new Panel {
                Dock = DockStyle.Fill,
                BackColor = Color.FromArgb(23, 23, 23),
                Visible = !isSelfTest
            };
            statusLabel = new Label {
                Text = "正在启动 SCIAuto 本地工作台...",
                ForeColor = Color.FromArgb(212, 212, 216),
                BackColor = Color.Transparent,
                Font = CreateUiFont(10.5f, FontStyle.Regular),
                AutoSize = false,
                TextAlign = ContentAlignment.MiddleCenter,
                Dock = DockStyle.Fill
            };
            var actionBar = new FlowLayoutPanel {
                Dock = DockStyle.Bottom,
                Height = 64,
                FlowDirection = FlowDirection.LeftToRight,
                WrapContents = false,
                Padding = new Padding(24, 12, 24, 12),
                BackColor = Color.FromArgb(23, 23, 23)
            };
            loading = new ActivityMark(Math.Max(58, statusLabel.Font.Height * 3)) { Name = "startupMotion" };
            statusLabel.Controls.Add(loading);
            statusLabel.Resize += (s,e) => {
                loading.Left = (statusLabel.Width - loading.Width) / 2;
                loading.Top = statusLabel.Height / 2 - loading.Height - statusLabel.Font.Height * 2;
            };
            retryButton = new Button {
                Text = "重试连接",
                Size = new Size(108, 34), AutoSize = true,
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(235, 235, 235),
                ForeColor = Color.FromArgb(23, 23, 23),
                Font = CreateUiFont(9.2f, FontStyle.Bold),
                Visible = false
            };
            retryButton.FlatAppearance.BorderSize = 0;
            retryButton.Click += (s, e) => {
                if (retryCallback != null) retryCallback();
            };
            configureButton = StartupAction("重新配置环境", () => {
                try {
                    if (ConfigureEnvironment(null) == SetupResult.Configured && retryCallback != null) retryCallback();
                } catch (Exception ex) {
                    MessageBox.Show(this, ex.Message, "SCIAuto", MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
            });
            configureButton.Name = "startupConfigure";
            diagnosticsButton = StartupAction("本机连接诊断", () => ConfigureEnvironment(LoopbackTarget),
                "无法打开本机连接诊断。可从下载助手重试。");
            diagnosticsButton.Name = "startupLoopback";
            browserButton = StartupAction("在浏览器中打开", () => OpenBrowserRoute(currentBaseUrl, currentRoute));
            runtimeButton = StartupAction("获取 WebView2", () => Process.Start(new ProcessStartInfo(
                "https://developer.microsoft.com/microsoft-edge/webview2/#download") { UseShellExecute = true }));
            actionBar.Controls.AddRange(new Control[] { retryButton, configureButton, diagnosticsButton, browserButton, runtimeButton });
            statusOverlay.Controls.Add(statusLabel);
            statusOverlay.Controls.Add(actionBar);

            Controls.Add(webView);
            Controls.Add(statusOverlay);
            if (!isSelfTest) statusOverlay.BringToFront();
        }

        Button StartupAction(string text, Action open, string failure = "无法打开链接，请检查 Windows 默认浏览器设置。") {
            var button = new Button {
                Text = text, Size = new Size(142, 34), AutoSize = true, FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(38, 38, 42), ForeColor = Color.FromArgb(236, 236, 236),
                Font = CreateUiFont(9.2f, FontStyle.Regular), Margin = new Padding(12, 3, 0, 0), Visible = false
            };
            button.FlatAppearance.BorderColor = Color.FromArgb(64, 64, 72);
            button.Click += (s, e) => {
                try { open(); }
                catch (System.ComponentModel.Win32Exception) {
                    MessageBox.Show(this, failure, "SCIAuto");
                }
            };
            return button;
        }

        internal void ShowConnecting(string message, Action onRetry) {
            retryCallback = onRetry;
            statusLabel.ForeColor = Color.FromArgb(212, 212, 216);
            loading.Visible = true;
            loading.AccessibleName = statusLabel.Text = message;
            retryButton.Visible = configureButton.Visible = diagnosticsButton.Visible = false;
            runtimeButton.Visible = browserButton.Visible = false;
            statusOverlay.Visible = true;
            statusOverlay.BringToFront();
            if (!Visible) Show();
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Activate();
            BringToFront();
            try { SetForegroundWindow(Handle); } catch { }
            Task ignored = EnsureWebViewReadyAsync();
        }

        internal void ShowStartupError(string message, Action onRetry, bool missingRuntime = false) {
            LogStartup("UI startup error: " + message);
            retryCallback = onRetry;
            loading.Visible = false;
            statusLabel.ForeColor = Color.FromArgb(248, 113, 113);
            statusLabel.Text = "SCIAuto 启动遇到问题：\r\n" + message;
            retryButton.Visible = onRetry != null;
            configureButton.Visible = diagnosticsButton.Visible = !missingRuntime && ConfigureEnvironment != null;
            runtimeButton.Visible = missingRuntime;
            browserButton.Visible = currentBaseUrl != null;
            statusOverlay.Visible = true;
            statusOverlay.BringToFront();
            if (!Visible) Show();
        }

        internal void ShowStartupStage(string message) {
            if (!IsDisposed && loading.Visible) loading.AccessibleName = statusLabel.Text = message;
        }

        void ConfigureInitialBounds() {
            Rectangle workArea = Screen.PrimaryScreen != null ? Screen.PrimaryScreen.WorkingArea : new Rectangle(0, 0, 1600, 1000);
            int defW = Math.Max(960, Math.Min(1440, workArea.Width - 40));
            int defH = Math.Max(640, Math.Min(900, workArea.Height - 40));

            if (selfTestMode) {
                ShowInTaskbar = false;
                Opacity = 0.0;
                StartPosition = FormStartPosition.Manual;
                Location = new Point(Math.Max(0, workArea.Left + 40), Math.Max(0, workArea.Top + 40));
                Size = new Size(defW, defH);
                lastNormalBounds = new Rectangle(Location, Size);
                return;
            }

            StartPosition = FormStartPosition.CenterScreen;
            Size = new Size(defW, defH);
            lastNormalBounds = new Rectangle(
                workArea.Left + Math.Max(0, (workArea.Width - defW) / 2),
                workArea.Top + Math.Max(0, (workArea.Height - defH) / 2),
                defW,
                defH
            );

            if (!File.Exists(boundsFilePath)) return;
            try {
                var saved = ReadJson(boundsFilePath);
                int w = saved.ContainsKey("width") ? Convert.ToInt32(saved["width"]) : defW;
                int h = saved.ContainsKey("height") ? Convert.ToInt32(saved["height"]) : defH;
                int x = saved.ContainsKey("x") ? Convert.ToInt32(saved["x"]) : lastNormalBounds.X;
                int y = saved.ContainsKey("y") ? Convert.ToInt32(saved["y"]) : lastNormalBounds.Y;
                bool max = saved.ContainsKey("maximized") && Convert.ToBoolean(saved["maximized"]);
                if (w >= 960 && h >= 640) {
                    var rect = new Rectangle(x, y, w, h);
                    bool visibleOnAnyScreen = Screen.AllScreens.Any(scr => scr.WorkingArea.IntersectsWith(rect));
                    if (visibleOnAnyScreen) {
                        StartPosition = FormStartPosition.Manual;
                        Bounds = rect;
                        lastNormalBounds = rect;
                    }
                }
                if (max) WindowState = FormWindowState.Maximized;
            } catch { }
        }

        void SaveWindowBounds() {
            if (selfTestMode || isFullScreen) return;
            try {
                Rectangle b = WindowState == FormWindowState.Normal ? Bounds : lastNormalBounds;
                if (b.Width < 960 || b.Height < 640) return;
                WriteJson(boundsFilePath, new Dictionary<string, object> {
                    { "x", b.X },
                    { "y", b.Y },
                    { "width", b.Width },
                    { "height", b.Height },
                    { "maximized", WindowState == FormWindowState.Maximized }
                });
            } catch { }
        }

        protected override void OnHandleCreated(EventArgs e) {
            base.OnHandleCreated(e);
            ImmersiveDarkApplied = ApplyImmersiveTitleBar(Handle, true);
        }

        protected override void OnResize(EventArgs e) {
            base.OnResize(e);
            if (!selfTestMode && !isFullScreen && WindowState == FormWindowState.Normal && Width >= 960 && Height >= 640) {
                lastNormalBounds = Bounds;
            }
        }

        protected override void OnLocationChanged(EventArgs e) {
            base.OnLocationChanged(e);
            if (!selfTestMode && !isFullScreen && WindowState == FormWindowState.Normal && Width >= 960 && Height >= 640) {
                lastNormalBounds = Bounds;
            }
        }

        protected override bool ProcessCmdKey(ref Message msg, Keys keyData) {
            if (keyData == Keys.F11) {
                ToggleFullScreen();
                return true;
            }
            if (!devToolsEnabled) {
                if (keyData == Keys.F5 || keyData == Keys.F12
                    || keyData == (Keys.Control | Keys.R)
                    || keyData == (Keys.Control | Keys.Shift | Keys.R)
                    || keyData == (Keys.Control | Keys.P)
                    || keyData == (Keys.Control | Keys.U)
                    || keyData == (Keys.Control | Keys.Shift | Keys.I)
                    || keyData == (Keys.Control | Keys.Shift | Keys.J)) {
                    return true;
                }
            }
            return base.ProcessCmdKey(ref msg, keyData);
        }

        internal void ToggleFullScreen() {
            if (!isFullScreen) {
                preFullScreenState = WindowState;
                preFullScreenBorder = FormBorderStyle;
                if (WindowState == FormWindowState.Maximized) WindowState = FormWindowState.Normal;
                FormBorderStyle = FormBorderStyle.None;
                WindowState = FormWindowState.Maximized;
                isFullScreen = true;
            } else {
                ExitFullScreen();
            }
        }

        internal void ExitFullScreen() {
            if (!isFullScreen) return;
            FormBorderStyle = preFullScreenBorder;
            WindowState = preFullScreenState;
            isFullScreen = false;
        }

        internal void PrepareHideToTray() {
            if (isFullScreen) ExitFullScreen();
            SaveWindowBounds();
        }

        static bool IsLoopbackOriginUri(Uri uri) {
            return uri != null
                && String.Equals(uri.Scheme, "http", StringComparison.OrdinalIgnoreCase)
                && String.Equals(uri.Host, "127.0.0.1", StringComparison.OrdinalIgnoreCase);
        }

        bool IsTrustedLoopbackSource(string source) {
            Uri srcUri;
            if (!Uri.TryCreate(source, UriKind.Absolute, out srcUri) || !IsLoopbackOriginUri(srcUri)) {
                return false;
            }
            if (currentBaseUrl != null && currentBaseUrl.Port > 0 && srcUri.Port != currentBaseUrl.Port) {
                return false;
            }
            return true;
        }

        static string BuildDesktopBridgeInitScript(bool allowDevTools) {
            string allowDevLit = allowDevTools ? "true" : "false";
            var assembly = typeof(Desktop).Assembly;
            var version = assembly.GetName().Version;
            var config = (AssemblyConfigurationAttribute)Attribute.GetCustomAttribute(
                assembly, typeof(AssemblyConfigurationAttribute));
            var build = config == null ? "" : config.Configuration ?? "";
            string versionLit = version == null || version.ToString(3) == "0.0.0"
                ? "null" : "'" + version.ToString(3) + "'";
            string buildLit = Regex.IsMatch(build, @"\A[0-9a-fA-F]{64}\z") ? "'" + build + "'" : "null";
            return @"(function() {
  if (window !== window.top || window.location.protocol !== 'http:' || window.location.hostname !== '127.0.0.1') {
    return;
  }
  const allowDev = " + allowDevLit + @";
  const pending = new Map();
  let lastUpdateClick = -Infinity;
  window.addEventListener('click', e => {
    if (e.isTrusted && e.target?.closest?.('[data-release-badge-trigger=true][aria-disabled=false]')) lastUpdateClick = performance.now();
  }, true);
  Object.defineProperty(window, '__sciautoTakeUpdateClick', {
    value: () => {
      const age = performance.now() - lastUpdateClick;
      lastUpdateClick = -Infinity;
      return age >= 0 && age < 60000;
    }
  });
  let seq = 1;
  function postHost(payload) {
    try {
      if (window.chrome && window.chrome.webview && typeof window.chrome.webview.postMessage === 'function') {
        window.chrome.webview.postMessage(JSON.stringify(payload));
        return true;
      }
    } catch (_) {}
    return false;
  }
  function callHost(type, extra) {
    return new Promise((resolve) => {
      const reqId = 'req_' + (seq++) + '_' + Date.now();
      pending.set(reqId, resolve);
      if (!postHost(Object.assign({ type: type, reqId: reqId }, extra || {}))) {
        pending.delete(reqId);
        resolve(type === 'configure-environment' || type === 'install-dependency' ? 'unavailable' : null);
        return;
      }
      // Building a selected sandbox can take much longer than a regular bridge call.
      if (type === 'configure-environment' || type === 'install-dependency' || type === 'open-docker-desktop') return;
      setTimeout(() => {
        if (pending.has(reqId)) {
          pending.delete(reqId);
          resolve(null);
        }
      }, 60000);
    });
  }
  Object.defineProperty(window, '__sciautoDesktopResolve', {
    configurable: false,
    enumerable: false,
    writable: false,
    value: function(reqId, result) {
      const fn = pending.get(reqId);
      if (fn) {
        pending.delete(reqId);
        fn(result);
      }
    }
  });
  const bridge = Object.freeze({
    isDesktopApp: true,
    supportsLocalImageBuild: true,
    supportsLoopbackDiagnostics: true,
    supportsScienceComponents: true,
    supportsDesktopUpdate: true,
    supportsHostReleaseCheck: true,
    version: " + versionLit + @",
    build: " + buildLit + @",
    platform: 'win32',
    refreshSession: function() { return callHost('refresh-session', {}); },
    pickDirectory: function(initialPath) { return callHost('pick-directory', { initialPath: initialPath || '' }); },
    revealPath: function(targetPath) { return callHost('reveal-path', { path: targetPath || '' }); },
    openLogs: function() { return callHost('open-logs', {}); },
    configureEnvironment: function(id) {
      if (arguments.length !== 1 || typeof id !== 'string') return Promise.resolve('unavailable');
      return callHost('configure-environment', { id: id });
    },
    installDependency: function(id) {
      if (arguments.length !== 1 || typeof id !== 'string') return Promise.resolve('unavailable');
      return callHost('install-dependency', { id: id });
    },
    dockerFirstRun: function() {
      return arguments.length ? Promise.resolve(null) : callHost('docker-first-run');
    },
    openDockerDesktop: function() {
      return arguments.length ? Promise.resolve('unavailable') : callHost('open-docker-desktop');
    },
    setThemeSource: function(theme) { postHost({ type: 'set-theme', theme: String(theme || 'dark') }); },
    toggleFullScreen: function() { postHost({ type: 'shortcut', action: 'toggle-fullscreen' }); }
  });
  Object.defineProperty(window, 'sciautoDesktop', {
    configurable: false,
    enumerable: true,
    writable: false,
    value: bridge
  });
  function emitAppShortcut(detail) {
    window.dispatchEvent(new CustomEvent('sciauto-desktop-shortcut', { detail: detail }));
  }
  window.addEventListener('keydown', function(e) {
    const key = e.key || '';
    const lower = key.toLowerCase();
    const mod = e.ctrlKey || e.metaKey;
    if (key === 'F11') {
      e.preventDefault();
      e.stopPropagation();
      postHost({ type: 'shortcut', action: 'toggle-fullscreen' });
      return;
    }
    if (!allowDev) {
      if (key === 'F5' || key === 'F12'
          || (mod && !e.altKey && (lower === 'r' || lower === 'p' || lower === 'u'))
          || (mod && e.shiftKey && (lower === 'i' || lower === 'j' || lower === 'c'))) {
        e.preventDefault();
        e.stopPropagation();
        return;
      }
    }
    if (mod && !e.altKey) {
      if (e.shiftKey && lower === 'h') {
        e.preventDefault();
        if (!e.repeat) emitAppShortcut({ action: 'health' });
      } else if (!e.shiftKey && lower === 'n') {
        e.preventDefault();
        emitAppShortcut({ action: 'new-task' });
      } else if (!e.shiftKey && lower === 'w') {
        e.preventDefault();
        emitAppShortcut({ action: 'close-tab' });
      } else if (!e.shiftKey && lower === 'k') {
        e.preventDefault();
        emitAppShortcut({ action: 'command-palette' });
      } else if (!e.shiftKey && key === ',') {
        e.preventDefault();
        emitAppShortcut({ action: 'preferences' });
      } else if (!e.shiftKey && /^[1-9]$/.test(key)) {
        e.preventDefault();
        emitAppShortcut({ action: 'select-tab-index', index: Number(key) - 1 });
      } else if ((e.shiftKey && (key === '[' || key === '{')) || key === 'PageUp') {
        e.preventDefault();
        emitAppShortcut({ action: 'cycle-tab', delta: -1 });
      } else if ((e.shiftKey && (key === ']' || key === '}')) || key === 'PageDown') {
        e.preventDefault();
        emitAppShortcut({ action: 'cycle-tab', delta: 1 });
      }
    }
  }, true);
  window.addEventListener('contextmenu', function(e) {
    if (e.defaultPrevented) return;
    const el = e.target;
    const tag = el && el.tagName ? el.tagName.toUpperCase() : '';
    const isEditable = Boolean(el && (tag === 'INPUT' || tag === 'TEXTAREA' || el.isContentEditable));
    const sel = window.getSelection ? String(window.getSelection() || '') : '';
    const anchor = el && el.closest ? el.closest('a[href]') : null;
    const linkUri = anchor ? String(anchor.href || '') : '';
    e.preventDefault();
    if (isEditable || sel.length > 0 || linkUri.length > 0) {
      postHost({
        type: 'context-menu',
        x: Math.round(e.clientX || 0),
        y: Math.round(e.clientY || 0),
        isEditable: isEditable,
        hasSelection: sel.length > 0,
        selectionText: sel,
        linkUri: linkUri
      });
    }
  }, false);
})();";
        }

        void ShowStudioEditContextMenu(Point clientPt, bool isEditable, bool hasSelection, string selectionText, string linkUri) {
            if (!isEditable && !hasSelection && String.IsNullOrEmpty(linkUri)) return;
            if (editContextMenu != null) {
                try { editContextMenu.Dispose(); } catch { }
                editContextMenu = null;
            }
            var menu = new ContextMenuStrip();
            var menuFont = new Font("Microsoft YaHei UI", 9.5f);
            int row = Math.Max(34, menuFont.Height * 2);
            var size = new Size(row * 5, row);
            StudioMenu.Style(menu, menuFont, row / 6);
            menu.MaximumSize = menu.MinimumSize = new Size(size.Width, 0);
            menu.Disposed += (s, e) => menuFont.Dispose();
            Action<string, string, EventHandler> addAction = (label, shortcut, onClick) => {
                var item = new StudioMenuItem(label, "", shortcut, null, size, null);
                item.Click += onClick;
                menu.Items.Add(item);
            };
            if (isEditable) {
                if (hasSelection) {
                    addAction("剪切", "Ctrl+X", async (s, e) => {
                        try { await webView.CoreWebView2.ExecuteScriptAsync("document.execCommand('cut')"); } catch { }
                    });
                    addAction("复制", "Ctrl+C", async (s, e) => {
                        try { await webView.CoreWebView2.ExecuteScriptAsync("document.execCommand('copy')"); } catch { }
                    });
                }
                if (Clipboard.ContainsText()) {
                    addAction("粘贴", "Ctrl+V", async (s, e) => {
                        try {
                            string clip = Clipboard.GetText();
                            var ser = new JavaScriptSerializer();
                            string escaped = ser.Serialize(clip);
                            await webView.CoreWebView2.ExecuteScriptAsync(
                                "(function(txt){ const a=document.activeElement; if(a&&(a.tagName==='INPUT'||a.tagName==='TEXTAREA')){ const s=a.selectionStart||0,e=a.selectionEnd||0; a.setRangeText(txt,s,e,'end'); a.dispatchEvent(new Event('input',{bubbles:true})); } else { document.execCommand('insertText',false,txt); } })(" + escaped + ")"
                            );
                        } catch { }
                    });
                }
                addAction("全选", "Ctrl+A", async (s, e) => {
                    try { await webView.CoreWebView2.ExecuteScriptAsync("document.execCommand('selectAll')"); } catch { }
                });
            } else if (hasSelection) {
                addAction("复制", "Ctrl+C", (s, e) => {
                    try {
                        if (!String.IsNullOrEmpty(selectionText)) Clipboard.SetText(selectionText);
                        else webView.CoreWebView2.ExecuteScriptAsync("document.execCommand('copy')");
                    } catch { }
                });
            }
            if (!String.IsNullOrEmpty(linkUri)) {
                if (menu.Items.Count > 0) menu.Items.Add(new ToolStripSeparator());
                addAction("复制链接", null, (s, e) => {
                    try { Clipboard.SetText(linkUri); } catch { }
                });
            }
            if (menu.Items.Count == 0) {
                menu.Dispose();
                return;
            }
            editContextMenu = menu;
            menu.Show(webView, clientPt);
        }

        void ResolveBridgePromise(string reqId, object value) {
            if (String.IsNullOrEmpty(reqId) || IsDisposed || Disposing || !IsHandleCreated ||
                webView.IsDisposed || webView.CoreWebView2 == null) return;
            try {
                var ser = new JavaScriptSerializer();
                string js = "window.__sciautoDesktopResolve && window.__sciautoDesktopResolve(" + ser.Serialize(reqId) + "," + ser.Serialize(value) + ");";
                webView.CoreWebView2.ExecuteScriptAsync(js);
            } catch { }
        }

        void QueueEnvironmentSetup(Dictionary<string, object> msg, string reqId, string type) {
            if (String.IsNullOrWhiteSpace(reqId) || !(msg["reqId"] is string) ||
                IsDisposed || Disposing || !IsHandleCreated) return;
            if (type == "open-docker-desktop") {
                QueueNativeAction(reqId, msg.Count == 2 && InstallDependency != null,
                    () => OpenDockerDesktop(this));
                return;
            }
            string id;
            if (!TryEnvironmentTarget(msg, out id)) {
                ResolveBridgePromise(reqId, "unavailable");
                return;
            }
            var action = type == "install-dependency" ? InstallDependency : ConfigureEnvironment;
            QueueNativeAction(reqId, action != null, () => action(id));
        }

        void QueueNativeAction(string reqId, bool allowed, Func<SetupResult> action) {
            if (currentBaseUrl == null || !allowed) {
                ResolveBridgePromise(reqId, "unavailable");
                return;
            }
            if (environmentPending) {
                ResolveBridgePromise(reqId, "busy");
                return;
            }
            // Exit WebMessageReceived before entering a modal message loop. Never deliver
            // a result to a different document if the user navigates during configuration.
            int page = documentGeneration;
            BeginInvoke((Action)(() => {
                string result = "unavailable";
                try {
                    if (page == documentGeneration && Visible && !Disposing && !IsDisposed &&
                        webView.Source != null && IsTrustedLoopbackSource(webView.Source.AbsoluteUri))
                        result = action().ToString().ToLowerInvariant();
                } catch (Exception ex) {
                    LogStartup("Environment setup error: " + ex.Message);
                    result = "error";
                } finally {
                    environmentPending = false;
                    if (page == documentGeneration) ResolveBridgePromise(reqId, result);
                }
            }));
            environmentPending = true;
        }

        internal Task<Uri> RefreshSessionAsync() {
            if (sessionCheck == null || sessionCheck.IsCompleted)
                sessionCheck = RefreshCurrentSessionAsync(currentBaseUrl, documentGeneration);
            return sessionCheck;
        }

        bool CurrentDocument(Uri previous, int page) {
            return !IsDisposed && !Disposing && page == documentGeneration &&
                Object.ReferenceEquals(currentBaseUrl, previous) && CoreWebView2Initialized &&
                webView.Source != null && IsTrustedLoopbackSource(webView.Source.AbsoluteUri);
        }

        async Task<Uri> RefreshCurrentSessionAsync(Uri previous, int page) {
            try {
                if (previous == null || !CurrentDocument(previous, page)) return null;
                var fresh = await CheckRunningSession(previous);
                var ticket = recovery;
                if (fresh == null && ticket != null && !environmentPending && CurrentDocument(previous, page))
                    fresh = await Task.Run(() => ticket.Recover(previous, crashBudget, sessionClock.ElapsedMilliseconds));
                if (fresh == null || !CurrentDocument(previous, page)) return null;
                crashBudget.Healthy(sessionClock.ElapsedMilliseconds);
                if (Object.ReferenceEquals(previous, fresh)) return previous;
                // Replace the bootstrap identity in this document only, leaving its route and unsaved inputs intact.
                var json = new JavaScriptSerializer();
                string script = "(() => {if (location.origin !== " + json.Serialize(previous.GetLeftPart(UriPartial.Authority)) +
                    " || sessionStorage.getItem('sciauto.window') !== " + json.Serialize(previous.Fragment.Substring(1)) +
                    ") return false; sessionStorage.setItem('sciauto.window'," + json.Serialize(fresh.Fragment.Substring(1)) +
                    "); return true;})()";
                if (await webView.CoreWebView2.ExecuteScriptAsync(script) != "true" || !CurrentDocument(previous,page)) return null;
                currentBaseUrl = fresh;
                recovery = LocalRecovery.Capture(fresh);
                LogStartup("Workbench session refreshed in place.");
                if (SessionChanged != null) SessionChanged(previous,fresh);
                return fresh;
            } catch (Exception ex) {
                LogStartup("Session refresh deferred: " + ex.GetType().Name);
                return null;
            }
        }

        async void OnCoreWebMessageReceived(object sender, CoreWebView2WebMessageReceivedEventArgs e) {
            try {
                if (!IsTrustedLoopbackSource(e.Source)) {
                    LogStartup("Blocked untrusted WebMessage from source: " + e.Source);
                    return;
                }
                string raw = e.TryGetWebMessageAsString();
                if (String.IsNullOrWhiteSpace(raw)) return;
                var ser = new JavaScriptSerializer();
                var msg = ser.Deserialize<Dictionary<string, object>>(raw);
                if (msg == null || !msg.ContainsKey("type")) return;
                string type = Convert.ToString(msg["type"]);
                string reqId = msg.ContainsKey("reqId") ? Convert.ToString(msg["reqId"]) : "";

                if (type == "refresh-session" && msg.Count == 2 && !String.IsNullOrEmpty(reqId)) {
                    int page = documentGeneration;
                    Uri session = await RefreshSessionAsync();
                    if (page == documentGeneration) ResolveBridgePromise(reqId, session != null);
                } else if (type=="configure-environment" && msg.ContainsKey("id") && (msg["id"] as string)=="desktop-update") {
                    if (msg.Count==3 && !String.IsNullOrWhiteSpace(reqId)) QueueDesktopUpdate(reqId);
                    else ResolveBridgePromise(reqId,"unavailable");
                } else if (type == "configure-environment" || type == "install-dependency" || type == "open-docker-desktop") {
                    QueueEnvironmentSetup(msg, reqId, type);
                } else if (type == "docker-first-run") {
                    bool allowed = msg.Count == 2 && currentBaseUrl != null && InstallDependency != null;
                    ResolveBridgePromise(reqId, allowed ? DockerFirstRun() : null);
                } else if (type == "set-theme") {
                    string theme = msg.ContainsKey("theme") ? Convert.ToString(msg["theme"]) : "dark";
                    bool isLight = String.Equals(theme, "light", StringComparison.OrdinalIgnoreCase);
                    Color bg = isLight ? Color.FromArgb(250, 250, 249) : Color.FromArgb(23, 23, 23);
                    BackColor = bg;
                    webView.DefaultBackgroundColor = Color.FromArgb(255, bg.R, bg.G, bg.B);
                    if (IsHandleCreated) ImmersiveDarkApplied = ApplyImmersiveTitleBar(Handle, !isLight);
                } else if (type == "shortcut") {
                    string act = msg.ContainsKey("action") ? Convert.ToString(msg["action"]) : "";
                    if (act == "toggle-fullscreen") ToggleFullScreen();
                } else if (type == "pick-directory") {
                    string initPath = msg.ContainsKey("initialPath") ? Convert.ToString(msg["initialPath"]) : "";
                    using (var fbd = new FolderBrowserDialog()) {
                        if (!String.IsNullOrWhiteSpace(initPath) && Directory.Exists(initPath)) {
                            fbd.SelectedPath = initPath;
                        } else {
                            fbd.SelectedPath = ResolveConfiguredProjectsDir() ?? "";
                        }
                        string chosen = fbd.ShowDialog(this) == DialogResult.OK ? fbd.SelectedPath : null;
                        ResolveBridgePromise(reqId, chosen);
                    }
                } else if (type == "reveal-path") {
                    string target = msg.ContainsKey("path") ? Convert.ToString(msg["path"]) : "";
                    bool ok = false;
                    if (!String.IsNullOrWhiteSpace(target)) {
                        string full = Path.GetFullPath(target);
                        if (File.Exists(full)) {
                            Process.Start(new ProcessStartInfo("explorer.exe", "/select," + Quote(full)) { UseShellExecute = false });
                            ok = true;
                        } else if (Directory.Exists(full)) {
                            Process.Start(new ProcessStartInfo(full) { UseShellExecute = true });
                            ok = true;
                        }
                    }
                    ResolveBridgePromise(reqId, ok);
                } else if (type == "open-logs") {
                    OpenLogsDirectory();
                    ResolveBridgePromise(reqId, true);
                } else if (type == "context-menu") {
                    int x = msg.ContainsKey("x") ? Convert.ToInt32(msg["x"]) : 0;
                    int y = msg.ContainsKey("y") ? Convert.ToInt32(msg["y"]) : 0;
                    bool isEditable = msg.ContainsKey("isEditable") && Convert.ToBoolean(msg["isEditable"]);
                    bool hasSel = msg.ContainsKey("hasSelection") && Convert.ToBoolean(msg["hasSelection"]);
                    string selTxt = msg.ContainsKey("selectionText") ? Convert.ToString(msg["selectionText"]) : "";
                    string linkUri = msg.ContainsKey("linkUri") ? Convert.ToString(msg["linkUri"]) : "";
                    ShowStudioEditContextMenu(new Point(x, y), isEditable, hasSel, selTxt, linkUri);
                }
            } catch (Exception ex) {
                LogStartup("OnCoreWebMessageReceived error: " + ex.Message);
            }
        }

        internal Task EnsureWebViewReadyAsync() {
            // Version lookup can fail before the first await. Only reuse a live or successful attempt.
            if (initTask == null || (initTask.IsCompleted && !CoreWebView2Initialized))
                initTask = InitializeCoreAsync();
            return initTask;
        }

        async Task InitializeCoreAsync() {
            try {
                RuntimeVersion = CoreWebView2Environment.GetAvailableBrowserVersionString();
                Exception primaryInitErr = null;
                try {
                    Directory.CreateDirectory(activeWebViewDataDir);
                    webViewEnv = await CoreWebView2Environment.CreateAsync(null, activeWebViewDataDir, null);
                    await webView.EnsureCoreWebView2Async(webViewEnv);
                } catch (Exception firstEx) {
                    if (selfTestMode) throw;
                    primaryInitErr = firstEx;
                }
                if (primaryInitErr != null) {
                    LogStartup("Primary WebView2 profile locked/unavailable (" + primaryInitErr.Message + "), falling back to per-process profile.");
                    activeWebViewDataDir = Path.Combine(stateDir, "webview2-session-" + Process.GetCurrentProcess().Id);
                    Directory.CreateDirectory(activeWebViewDataDir);
                    webViewEnv = await CoreWebView2Environment.CreateAsync(null, activeWebViewDataDir, null);
                    await webView.EnsureCoreWebView2Async(webViewEnv);
                }

                CoreWebView2 core = webView.CoreWebView2;
                CoreWebView2Settings settings = core.Settings;
                settings.IsStatusBarEnabled = false;
                settings.AreDefaultContextMenusEnabled = false;
                settings.AreDevToolsEnabled = devToolsEnabled;
                settings.IsZoomControlEnabled = false;
                settings.AreBrowserAcceleratorKeysEnabled = devToolsEnabled;
                settings.IsBuiltInErrorPageEnabled = false;
                settings.IsWebMessageEnabled = true;

                await core.AddScriptToExecuteOnDocumentCreatedAsync(BuildDesktopBridgeInitScript(devToolsEnabled));

                core.ContextMenuRequested += (s, e) => {
                    e.Handled = true;
                    try {
                        var target = e.ContextMenuTarget;
                        if (target != null) {
                            ShowStudioEditContextMenu(
                                e.Location,
                                target.IsEditable,
                                target.HasSelection,
                                target.HasSelection ? target.SelectionText : "",
                                target.HasLinkUri ? target.LinkUri : ""
                            );
                        }
                    } catch { }
                };

                core.WebMessageReceived += OnCoreWebMessageReceived;

                core.NavigationStarting += (s, e) => {
                    Uri navUri;
                    if (Uri.TryCreate(e.Uri, UriKind.Absolute, out navUri)) {
                        if ((navUri.Scheme == "http" || navUri.Scheme == "https" || navUri.Scheme == "mailto")
                            && !String.Equals(navUri.Host, "127.0.0.1", StringComparison.OrdinalIgnoreCase)) {
                            e.Cancel = true;
                            try { Process.Start(new ProcessStartInfo(navUri.AbsoluteUri) { UseShellExecute = true }); } catch { }
                        }
                    }
                    if (!e.Cancel) ++documentGeneration;
                };

                core.DocumentTitleChanged += (s, e) => {
                    try {
                        string title = core.DocumentTitle;
                        if (!String.IsNullOrWhiteSpace(title) && !title.StartsWith("http://", StringComparison.OrdinalIgnoreCase)) {
                            Text = title.IndexOf("SCIAuto", StringComparison.OrdinalIgnoreCase) >= 0 ? title : ("SCIAuto · " + title);
                        } else {
                            Text = "SCIAuto";
                        }
                    } catch { }
                };

                core.NewWindowRequested += (s, e) => {
                    Uri targetUri;
                    if (Uri.TryCreate(e.Uri, UriKind.Absolute, out targetUri)) {
                        bool isLoopback = IsLoopbackOriginUri(targetUri) && (currentBaseUrl == null || targetUri.Port == currentBaseUrl.Port);
                        if (isLoopback) {
                            e.Handled = true;
                            core.Navigate(targetUri.AbsoluteUri);
                        } else if (targetUri.Scheme == "http" || targetUri.Scheme == "https" || targetUri.Scheme == "mailto") {
                            e.Handled = true;
                            try { Process.Start(new ProcessStartInfo(targetUri.AbsoluteUri) { UseShellExecute = true }); } catch { }
                        }
                    }
                };

                core.NavigationCompleted += async (s, e) => {
                    if (IsDisposed) return;
                    if (!selfTestMode) {
                        statusOverlay.Visible = false;
                        webView.BringToFront();
                        try {
                            string rawTheme = await core.ExecuteScriptAsync("document.documentElement.classList.contains('dark') ? 'dark' : (document.documentElement.getAttribute('data-theme') || 'dark')");
                            bool isLight = rawTheme != null && rawTheme.IndexOf("light", StringComparison.OrdinalIgnoreCase) >= 0;
                            if (!IsDisposed && IsHandleCreated) {
                                ImmersiveDarkApplied = ApplyImmersiveTitleBar(Handle, !isLight);
                            }
                        } catch { }
                    }
                };

                CoreWebView2Initialized = true;
                LogStartup("CoreWebView2 initialized (" + RuntimeVersion + ") dir=" + activeWebViewDataDir);
                if (!String.IsNullOrEmpty(pendingNavigateUrl)) {
                    string target = pendingNavigateUrl;
                    pendingNavigateUrl = null;
                    core.Navigate(target);
                }
            } catch (Exception ex) {
                LogStartup("InitializeCoreAsync failed: " + ex.ToString());
                if (selfTestMode) throw;
                bool missing = ex is WebView2RuntimeNotFoundException;
                ShowStartupError(missing
                    ? "未找到可用的 Microsoft Edge WebView2 运行时。\r\n安装后可重试，也可以使用浏览器打开工作台。"
                    : "桌面渲染组件初始化失败：" + ex.Message, retryCallback, missing);
            }
        }

        internal async Task<bool> ShowHealthAsync() {
            var session = currentBaseUrl;
            int page = documentGeneration;
            if (session == null || !CurrentDocument(session, page) || statusOverlay.Visible) return false;
            ShowAndNavigate(null, null, false);
            if (!CurrentDocument(session, page)) return false;
            const string script = @"(() => {
                if (!window.sciautoDesktop) return false;
                return !window.dispatchEvent(new CustomEvent('sciauto-desktop-shortcut',
                    {cancelable:true, detail:{action:'health'}}));
            })()";
            string result = await webView.CoreWebView2.ExecuteScriptAsync(script);
            return result == "true" && CurrentDocument(session, page);
        }

        internal void ShowAndNavigate(Uri baseUrl, string routePath, bool preserveIfSameOriginRoot) {
            if (!Visible) Show();
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            Activate();
            BringToFront();
            try { SetForegroundWindow(Handle); } catch { }

            if (baseUrl == null) return;
            bool sameSession = currentBaseUrl != null
                && currentBaseUrl.Fragment == baseUrl.Fragment
                && currentBaseUrl.Scheme == baseUrl.Scheme
                && String.Equals(currentBaseUrl.Host, baseUrl.Host, StringComparison.OrdinalIgnoreCase)
                && currentBaseUrl.Port == baseUrl.Port;
            if (!sameSession) recovery = LocalRecovery.Capture(baseUrl);
            currentBaseUrl = baseUrl;
            currentRoute = routePath;

            bool isRootRoute = String.IsNullOrEmpty(routePath) || routePath == "/";
            if (preserveIfSameOriginRoot && isRootRoute && sameSession && CoreWebView2Initialized && webView.Source != null) {
                statusOverlay.Visible = false;
                webView.BringToFront();
                return;
            }

            string target = BuildRoutedUrl(baseUrl, routePath);
            if (CoreWebView2Initialized && webView.CoreWebView2 != null) {
                webView.CoreWebView2.Navigate(target);
            } else {
                pendingNavigateUrl = target;
                Task ignored = EnsureWebViewReadyAsync();
            }
        }

        bool AskToDiscard(bool knownDirty) {
            string message = knownDirty ? "仍有未保存的草稿，退出后将丢失。" :
                "暂时无法确认是否有未保存的草稿。退出可能导致草稿丢失。";
            return MessageBox.Show(Visible ? this : null, message + "\r\n仍要退出桌面端吗？", "SCIAuto",
                MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) == DialogResult.Yes;
        }

        async Task<bool?> CheckDraftsAsync() {
            try {
                if (!CoreWebView2Initialized || webView.Source == null ||
                    !IsTrustedLoopbackSource(webView.Source.AbsoluteUri)) return false;
                // Disposing WebView2 bypasses beforeunload. Ask only for the cancellation bit.
                string reply = await webView.CoreWebView2.ExecuteScriptAsync(
                    "!window.dispatchEvent(new Event('sciauto-check-drafts',{cancelable:true}))");
                bool dirty;
                if (Boolean.TryParse(reply, out dirty)) return dirty;
            } catch { return null; }
            return null;
        }

        internal async Task<bool> ConfirmExitAsync() {
            if (checkingExit || IsDisposed || Disposing) return false;
            checkingExit = true;
            int page = documentGeneration;
            try {
                var check = CheckDraftsAsync();
                bool? dirty = await Task.WhenAny(check, Task.Delay(1500)) == check ? await check : null;
                if (dirty != false) await Task.Yield(); // Keep modal UI outside WebView callbacks.
                if (IsDisposed || Disposing || page != documentGeneration) return false;
                bool leave = dirty == false || ConfirmDiscard(dirty.HasValue);
                return leave && !IsDisposed && !Disposing && page == documentGeneration;
            } finally { checkingExit = false; }
        }

        async void RequestUserClose() {
            await Task.Yield(); // Leave the first FormClosing callback before closing again.
            if (IsDisposed || !await ConfirmExitAsync()) return;
            AllowPermanentClose = true;
            Close();
        }

        protected override void OnFormClosing(FormClosingEventArgs e) {
            if (updateLocked && !AllowPermanentClose && e.CloseReason==CloseReason.UserClosing) {
                e.Cancel=true;
                return;
            }
            if (!AllowPermanentClose && e.CloseReason == CloseReason.UserClosing) {
                e.Cancel = true;
                if (exitOnUserClose) {
                    RequestUserClose();
                    return;
                }
                PrepareHideToTray();
                Hide();
                return;
            }
            if (isFullScreen) ExitFullScreen();
            SaveWindowBounds();
            if (editContextMenu != null) {
                try { editContextMenu.Dispose(); } catch { }
                editContextMenu = null;
            }
            base.OnFormClosing(e);
        }
    }

    // A modal first-run wizard can leave a plain SynchronizationContext.
    // Its Post uses a pool thread, which cannot host WebView2 or exit the UI loop.
    static WindowsFormsSynchronizationContext DesktopDispatcher() {
        var dispatcher = SynchronizationContext.Current as WindowsFormsSynchronizationContext;
        if (dispatcher == null) {
            dispatcher = new WindowsFormsSynchronizationContext();
            SynchronizationContext.SetSynchronizationContext(dispatcher);
        }
        return dispatcher;
    }

    sealed class TrayAppContext : ApplicationContext {
        readonly NotifyIcon trayIcon;
        readonly ContextMenuStrip trayMenu;
        readonly Icon appIcon;
        readonly EventWaitHandle wakeEvent;
        readonly EventWaitHandle stopEvent;
        readonly SynchronizationContext uiSync;
        readonly bool useExternalBrowser;
        readonly bool devToolsEnabled;
        StudioDesktopWindow mainWindow;
        volatile bool closing;
        bool connectingBackend;
        bool configuring;
        Uri cachedUrl;

        public TrayAppContext(
            bool startHidden,
            bool openInBrowser,
            bool enableDevTools,
            EventWaitHandle sharedWake,
            EventWaitHandle sharedStop
        ) {
            useExternalBrowser = openInBrowser;
            devToolsEnabled = enableDevTools;
            wakeEvent = sharedWake;
            stopEvent = sharedStop;
            uiSync = DesktopDispatcher();
            appIcon = LoadAppIcon();
            trayMenu = BuildStudioTrayMenu(
                route => SafeNavigate(route, route == "/"),
                () => SafeOpenProjectsDir(),
                () => SafeOpenLogsDir(),
                () => SafeReconfigure(),
                () => SafeRestartBackend(),
                () => ShutdownTray(false),
                () => ShutdownTray(true),
                ShowHealth
            );
            trayIcon = new NotifyIcon {
                Icon = appIcon,
                Text = FormatTrayTooltip(),
                ContextMenuStrip = trayMenu,
                Visible = true
            };
            trayIcon.MouseClick += (s, e) => {
                if (e.Button == MouseButtons.Left) SafeNavigate("/", true);
            };
            trayIcon.DoubleClick += (s, e) => SafeNavigate("/", true);

            var wakeThread = new Thread(ListenSignals) { IsBackground = true, Name = "SCIAutoTraySignalListener" };
            wakeThread.Start();

            if (!startHidden) uiSync.Post(_ => SafeNavigate("/", false), null);
        }

        async void ShowHealth() {
            if (closing) return;
            try {
                if (mainWindow != null && !mainWindow.IsDisposed && await mainWindow.ShowHealthAsync()) return;
            } catch (Exception) {
                // The document or the WebView may have closed while the script was queued.
            }
            if (!closing) MessageBox.Show(
                "未找到可诊断的桌面工作台。请在工作台的设置或总控中打开健康诊断。若无法启动，请从启动页进入本机连接诊断。",
                "SCIAuto · 健康诊断", MessageBoxButtons.OK, MessageBoxIcon.Information);
        }

        void EnsureWindowInstance() {
            if (!useExternalBrowser && (mainWindow == null || mainWindow.IsDisposed)) {
                mainWindow = new StudioDesktopWindow(appIcon, false, false, devToolsEnabled);
                mainWindow.SessionChanged = (previous, fresh) => {
                    if (Object.ReferenceEquals(cachedUrl, previous)) cachedUrl = fresh;
                };
                mainWindow.ConfigureEnvironment = Reconfigure;
                mainWindow.ReserveUpdate=()=>{
                    if (closing || connectingBackend || configuring) return false;
                    configuring=true;
                    return true;
                };
                mainWindow.ReleaseUpdate=()=>{ configuring=false; };
                mainWindow.FinishUpdate=()=>{
                    closing=true;
                    trayIcon.Visible=false;
                    mainWindow.AllowPermanentClose=true;
                    mainWindow.Close();
                    ExitThread();
                };
                mainWindow.InstallDependency = id => {
                    if (closing) return SetupResult.Unavailable;
                    if (connectingBackend || configuring) return SetupResult.Busy;
                    configuring = true;
                    try { return ShowProvisionDialog(id, mainWindow); }
                    finally { configuring = false; }
                };
            }
        }

        void ListenSignals() {
            var handles = new WaitHandle[] { wakeEvent, stopEvent };
            while (!closing) {
                int idx;
                try { idx = WaitHandle.WaitAny(handles, 1000); }
                catch { break; }
                if (closing) break;
                if (idx == 0) {
                    uiSync.Post(_ => { if (!closing) SafeNavigate("/", true); }, null);
                } else if (idx == 1) {
                    uiSync.Post(_ => { if (!closing) ShutdownTray(false); }, null);
                    // A draft can cancel the exit. Keep listening for subsequent requests.
                }
            }
        }

        void PresentRoute(string route, bool preserveIfSameOriginRoot) {
            if (cachedUrl == null) return;
            if (useExternalBrowser) {
                OpenBrowserRoute(cachedUrl, route);
                return;
            }
            EnsureWindowInstance();
            mainWindow.ShowAndNavigate(cachedUrl, route, preserveIfSameOriginRoot);
        }

        async void SafeNavigate(string route, bool preserveIfSameOriginRoot) {
            if (closing || configuring) return;
            try {
                if (cachedUrl != null) {
                    var previous = cachedUrl;
                    var fresh = useExternalBrowser || mainWindow == null || mainWindow.IsDisposed
                        ? await CheckRunningSession(previous) : await mainWindow.RefreshSessionAsync();
                    if (closing || configuring || (!Object.ReferenceEquals(cachedUrl, previous) && !Object.ReferenceEquals(cachedUrl,fresh))) return;
                    if (fresh != null) {
                        cachedUrl = fresh;
                        trayIcon.Text = FormatTrayTooltip();
                        PresentRoute(route, preserveIfSameOriginRoot);
                        return;
                    }
                }
                string profilePath = Path.Combine(stateDir, "setup-profile.json");
                if (!File.Exists(profilePath)) {
                    if (ShowSetupWizardDialog() != SetupResult.Configured) return;
                }
                if (!useExternalBrowser) {
                    EnsureWindowInstance();
                    mainWindow.ShowConnecting("正在启动 SCIAuto 本地服务…", () => SafeNavigate(route, false));
                }
                if (connectingBackend) return;
                connectingBackend = true;
                try {
                    IProgress<string> progress = new Progress<string>(text => {
                        if (connectingBackend && !closing && mainWindow != null) mainWindow.ShowStartupStage(text);
                    });
                    cachedUrl = await Task.Run(() => EnsureBackendReady(false,progress.Report));
                } finally {
                    connectingBackend = false;
                }
                if (closing) return;
                trayIcon.Text = FormatTrayTooltip();
                PresentRoute(route, preserveIfSameOriginRoot);
                ShowPairWarning();
            } catch (Exception ex) {
                LogStartup("SafeNavigate error: " + ex.ToString());
                if (!useExternalBrowser && mainWindow != null && !mainWindow.IsDisposed) {
                    mainWindow.ShowStartupError(ex.Message, () => SafeNavigate(route, false));
                } else {
                    MessageBox.Show(ex.Message, "SCIAuto", MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
            }
        }

        void SafeOpenProjectsDir() {
            try {
                string dir = ResolveConfiguredProjectsDir();
                if (dir == null) { SafeNavigate("/mission-control", false); return; }
                Directory.CreateDirectory(dir);
                Process.Start(new ProcessStartInfo(dir) { UseShellExecute = true });
            } catch (Exception ex) {
                MessageBox.Show(ex.Message, "SCIAuto", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }

        void SafeOpenLogsDir() {
            try {
                OpenLogsDirectory();
            } catch (Exception ex) {
                MessageBox.Show(ex.Message, "SCIAuto", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }

        void SafeReconfigure() {
            try {
                if (Reconfigure(null) == SetupResult.Configured) SafeNavigate("/", false);
            } catch (Exception ex) {
                MessageBox.Show(ex.Message, "SCIAuto", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }

        SetupResult Reconfigure(string target) {
            if (closing) return SetupResult.Unavailable;
            if (connectingBackend || configuring) return SetupResult.Busy;
            configuring = true;
            try {
                var result = ShowSetupWizardDialog(target, target == null ? null : mainWindow);
                if (closing) return SetupResult.Unavailable;
                if (target != LoopbackTarget && target != ScienceTarget && result != SetupResult.Cancelled) {
                    cachedUrl = null;
                    trayIcon.Text = FormatTrayTooltip();
                }
                return result;
            } finally {
                configuring = false;
            }
        }

        void ShowPairWarning() {
            if (hostPairWarning != null)
                trayIcon.ShowBalloonTip(8000, "SCIAuto · 宿主模型连接暂不可用", hostPairWarning, ToolTipIcon.Warning);
        }

        void SafeRestartBackend() {
            if (configuring || connectingBackend || closing) return;
            try {
                StopConfiguredBackend();
                cachedUrl = EnsureBackendReady();
                trayIcon.Text = FormatTrayTooltip();
                PresentRoute("/", false);
                ShowPairWarning();
            } catch (Exception ex) {
                MessageBox.Show(ex.Message, "SCIAuto", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }

        bool CanShutdownTray(bool stopBackend) {
            if (mainWindow!=null && mainWindow.UpdateLocked) return false;
            if (closing) return false;
            if (!stopBackend || !(configuring || connectingBackend)) return true;
            MessageBox.Show("工作台正在配置或启动，请完成后再停止服务。", "SCIAuto", MessageBoxButtons.OK, MessageBoxIcon.Information);
            return false;
        }

        async void ShutdownTray(bool stopBackend) {
            if (!CanShutdownTray(stopBackend)) return;
            var window = mainWindow;
            if (window != null && !window.IsDisposed) {
                if (!await window.ConfirmExitAsync() || window != mainWindow || !CanShutdownTray(stopBackend)) return;
            }
            if (stopBackend) {
                try { StopConfiguredBackend(); }
                catch (Exception ex) {
                    MessageBox.Show(ex.Message, "停止服务失败，已保留托盘", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return;
                }
            }
            closing = true;
            try { trayIcon.Visible = false; } catch { }
            if (mainWindow != null && !mainWindow.IsDisposed) {
                try {
                    mainWindow.AllowPermanentClose = true;
                    mainWindow.Close();
                    mainWindow.Dispose();
                } catch { }
            }
            ExitThread();
        }

        protected override void Dispose(bool disposing) {
            closing = true;
            if (disposing) {
                if (mainWindow != null && !mainWindow.IsDisposed) {
                    try {
                        mainWindow.AllowPermanentClose = true;
                        mainWindow.Close();
                        mainWindow.Dispose();
                    } catch { }
                }
                try { trayIcon.Visible = false; trayIcon.Dispose(); } catch { }
                try { trayMenu.Dispose(); } catch { }
                try { appIcon.Dispose(); } catch { }
                try { wakeEvent.Set(); wakeEvent.Dispose(); } catch { }
                try { stopEvent.Dispose(); } catch { }
            }
            base.Dispose(disposing);
        }
    }

    internal static bool ProfileNeedsDockerRebuild(Dictionary<string, object> profile, Dictionary<string, object> manifest) {
        if (profile == null || manifest == null) return true;
        bool built = profile.ContainsKey("imagesBuilt") && Convert.ToBoolean(profile["imagesBuilt"]);
        if (!built) return true;
        foreach (string key in new[] { "version", "applicationCommit", "wheelSHA256" }) {
            string expected = manifest.ContainsKey(key) ? Convert.ToString(manifest[key]) : "";
            if (expected.Length != 0 && (!profile.ContainsKey(key) || Convert.ToString(profile[key]) != expected)) return true;
        }
        return false;
    }

    sealed class WindowSelfTestContext : ApplicationContext {
        readonly StudioDesktopWindow win;
        readonly Icon ico;
        readonly bool devToolsRequested;
        readonly System.Windows.Forms.Timer timeoutTimer;
        public Dictionary<string, object> Report { get; private set; }

        public WindowSelfTestContext(bool enableDevTools) {
            devToolsRequested = enableDevTools;
            Report = new Dictionary<string, object> { { "ok", false } };
            ico = LoadAppIcon();
            win = new StudioDesktopWindow(ico, true, true, enableDevTools);
            timeoutTimer = new System.Windows.Forms.Timer { Interval = 18000 };
            timeoutTimer.Tick += (s, e) => {
                timeoutTimer.Stop();
                Report["error"] = "window-self-test timed out";
                Finish();
            };
            timeoutTimer.Start();
            win.Shown += async (s, e) => { await RunChecksAsync(); };
            int mainThread = Thread.CurrentThread.ManagedThreadId;
            SynchronizationContext.SetSynchronizationContext(new SynchronizationContext());
            DesktopDispatcher().Post(_ => {
                if (Thread.CurrentThread.ManagedThreadId != mainThread ||
                    Thread.CurrentThread.GetApartmentState() != ApartmentState.STA) {
                    Report["error"] = "Window dispatch left the STA thread";
                    Finish();
                    return;
                }
                Report["wizardDispatchSTA"] = true;
                win.Show();
            }, null);
        }

        async Task<bool> NavigateAndWaitAsync(Action triggerNavigate) {
            var navDone = new TaskCompletionSource<bool>();
            EventHandler<CoreWebView2NavigationCompletedEventArgs> onNav = null;
            onNav = (s, e) => {
                win.WebViewControl.CoreWebView2.NavigationCompleted -= onNav;
                navDone.TrySetResult(e.IsSuccess);
            };
            win.WebViewControl.CoreWebView2.NavigationCompleted += onNav;
            triggerNavigate();
            return await navDone.Task;
        }

        async Task<bool> CheckEnvironmentBridgeAsync(CoreWebView2 core) {
            var opened = new List<string>();
            win.ConfigureEnvironment = id => {
                opened.Add(id);
                return SetupResult.Cancelled;
            };
            win.InstallDependency = id => {
                opened.Add("install-" + id);
                return SetupResult.Installed;
            };
            string ready = await core.ExecuteScriptAsync(@"(() => {
                const configure = window.sciautoDesktop?.configureEnvironment;
                const install = window.sciautoDesktop?.installDependency;
                if (typeof configure !== 'function' || typeof install !== 'function') return false;
                const desktop = window.sciautoDesktop;
                if (!desktop.dockerFirstRun || !desktop.openDockerDesktop || !desktop.supportsLocalImageBuild ||
                    !desktop.supportsLoopbackDiagnostics || !desktop.supportsScienceComponents) return false;
                Promise.all([configure('unknown'), configure('r', true), configure('r')])
                  .then(async results => results.concat(await configure('docker-build')))
                  .then(async results => results.concat(await configure('loopback', true), await configure('loopback')))
                  .then(async results => results.concat(await configure('science-components', 'path'), await configure('science-components')))
                  .then(async results => results.concat(await install('r', 'other'), await install('../r'), await install('typst')))
                  .then(async results => results.concat(await desktop.openDockerDesktop('other'),
                      (await desktop.dockerFirstRun('other'))===null,typeof (await desktop.dockerFirstRun())?.desktop))
                  .then(results => window.bridgeChecked = results.join(','));
                return true;
            })()");
            if (ready != "true") return false;
            for (int i = 0; i < 40; ++i) {
                if (await core.ExecuteScriptAsync("window.bridgeChecked === 'unavailable,unavailable,cancelled,cancelled,unavailable,cancelled,unavailable,cancelled,unavailable,unavailable,installed,unavailable,true,boolean'") == "true")
                    return opened.SequenceEqual(new[] {"r", "docker-build", "loopback", "science-components", "install-typst"});
                await Task.Delay(25);
            }
            return false;
        }

        async Task RunChecksAsync() {
            TcpListener probeServer = null;
            try {
                await win.EnsureWebViewReadyAsync();
                CoreWebView2 core = win.WebViewControl.CoreWebView2;

                // 1) Non-loopback origin (about:blank via NavigateToString) must NOT receive window.sciautoDesktop
                bool blankNavOk = await NavigateAndWaitAsync(() => core.NavigateToString(
                    "<!doctype html><html data-theme='dark'><head><meta charset='utf-8'><title>SCIAuto</title></head><body style='background:#171717;color:#ececec'>blank</body></html>"
                ));
                string offLoopbackJson = await core.ExecuteScriptAsync("typeof window.sciautoDesktop === 'undefined'");
                bool bridgeBlockedOffLoopback = blankNavOk && String.Equals((offLoopbackJson ?? "").Trim(), "true", StringComparison.OrdinalIgnoreCase);

                // 2) Ephemeral 127.0.0.1 loopback server MUST receive frozen window.sciautoDesktop bridge
                probeServer = new TcpListener(IPAddress.Loopback, 0);
                probeServer.Start();
                int probePort = ((IPEndPoint)probeServer.LocalEndpoint).Port;
                Task serverTask = Task.Run(() => {
                    try {
                        using (TcpClient client = probeServer.AcceptTcpClient())
                        using (NetworkStream ns = client.GetStream()) {
                            byte[] reqBuf = new byte[1024];
                            int ignored = ns.Read(reqBuf, 0, reqBuf.Length);
                            string html = "<!doctype html><html class='dark' data-theme='dark'><head><meta charset='utf-8'><title>SCIAuto</title></head><body style='background:#171717;color:#ececec'>loopback-ok</body></html>";
                            byte[] bodyBytes = Encoding.UTF8.GetBytes(html);
                            string hdr = "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: " + bodyBytes.Length + "\r\nConnection: close\r\n\r\n";
                            byte[] hdrBytes = Encoding.ASCII.GetBytes(hdr);
                            ns.Write(hdrBytes, 0, hdrBytes.Length);
                            ns.Write(bodyBytes, 0, bodyBytes.Length);
                            ns.Flush();
                        }
                    } catch { }
                });
                Uri loopbackUri = new Uri("http://127.0.0.1:" + probePort + "/");
                bool loopNavOk = await NavigateAndWaitAsync(() => win.ShowAndNavigate(loopbackUri, "/", false));
                await serverTask;
                string onLoopbackJson = await core.ExecuteScriptAsync(
                    "Boolean(window.sciautoDesktop && window.sciautoDesktop.isDesktopApp === true && typeof window.sciautoDesktop.pickDirectory === 'function' && typeof window.sciautoDesktop.revealPath === 'function' && typeof window.sciautoDesktop.openLogs === 'function' && typeof window.sciautoDesktop.setThemeSource === 'function')"
                );
                bool bridgeInjectedOnLoopback = loopNavOk && String.Equals((onLoopbackJson ?? "").Trim(), "true", StringComparison.OrdinalIgnoreCase);
                bool environmentVerified = bridgeInjectedOnLoopback && await CheckEnvironmentBridgeAsync(core);

                // 3) Fullscreen F11 exit-before-tray-hide invariant
                win.ToggleFullScreen();
                bool enteredFs = win.IsFullScreen;
                win.PrepareHideToTray();
                bool exitedFsCleanly = enteredFs && !win.IsFullScreen;

                bool iconOk = win.Icon != null && win.Icon.Width > 0 && win.Icon.Height > 0;
                bool nativeWin = win.Handle != IntPtr.Zero;
                bool coreReady = win.CoreWebView2Initialized && blankNavOk && loopNavOk;
                string ver = win.RuntimeVersion ?? "";
                CoreWebView2Settings st = core.Settings;
                bool statusBarOff = !st.IsStatusBarEnabled;
                bool ctxMenuOff = !st.AreDefaultContextMenusEnabled;
                bool accelMatches = st.AreBrowserAcceleratorKeysEnabled == devToolsRequested;
                bool devToolsMatches = st.AreDevToolsEnabled == devToolsRequested;

                bool allOk = nativeWin
                    && !DefaultOpensExternalBrowser
                    && win.ImmersiveDarkApplied
                    && iconOk
                    && coreReady
                    && !String.IsNullOrEmpty(ver)
                    && statusBarOff
                    && ctxMenuOff
                    && accelMatches
                    && devToolsMatches
                    && bridgeInjectedOnLoopback
                    && bridgeBlockedOffLoopback
                    && environmentVerified
                    && exitedFsCleanly
                    && win.Width >= 960
                    && win.Height >= 640;
                Report = new Dictionary<string, object> {
                    { "ok", allOk },
                    { "wizardDispatchSTA", Report["wizardDispatchSTA"] },
                    { "nativeWindow", nativeWin },
                    { "opensExternalBrowserByDefault", DefaultOpensExternalBrowser },
                    { "immersiveDarkTitleBar", win.ImmersiveDarkApplied },
                    { "iconLoaded", iconOk },
                    { "coreWebView2Initialized", coreReady },
                    { "webview2RuntimeVersion", ver },
                    { "desktopName", desktopName },
                    { "webViewUserDataIsolated", !String.IsNullOrEmpty(win.ActiveWebViewDataDir) },
                    { "windowWidth", win.Width },
                    { "windowHeight", win.Height },
                    { "statusBarEnabled", st.IsStatusBarEnabled },
                    { "defaultContextMenusEnabled", st.AreDefaultContextMenusEnabled },
                    { "browserAcceleratorKeysEnabled", st.AreBrowserAcceleratorKeysEnabled },
                    { "devToolsEnabled", st.AreDevToolsEnabled },
                    { "desktopBridgeInjectedOnLoopback", bridgeInjectedOnLoopback },
                    { "desktopBridgeBlockedOffLoopback", bridgeBlockedOffLoopback },
                    { "environmentBridgeVerified", environmentVerified },
                    { "fullscreenExitBeforeTrayHideVerified", exitedFsCleanly }
                };
            } catch (Exception ex) {
                Report = new Dictionary<string, object> {
                    { "ok", false },
                    { "error", ex.Message }
                };
            } finally {
                if (probeServer != null) {
                    try { probeServer.Stop(); } catch { }
                }
                Finish();
            }
        }

        void Finish() {
            string usedDir = win.ActiveWebViewDataDir;
            try { timeoutTimer.Stop(); timeoutTimer.Dispose(); } catch { }
            try {
                if (!win.IsDisposed) {
                    win.AllowPermanentClose = true;
                    win.Close();
                    win.Dispose();
                }
            } catch { }
            try { ico.Dispose(); } catch { }
            try {
                if (!String.IsNullOrEmpty(usedDir) && Directory.Exists(usedDir)) Directory.Delete(usedDir, true);
            } catch { }
            ExitThread();
        }
    }

    static int RunWindowSelfTest(bool enableDevTools) {
        var ctx = new WindowSelfTestContext(enableDevTools);
        Application.Run(ctx);
        var ser = new JavaScriptSerializer();
        byte[] utf8 = new UTF8Encoding(false).GetBytes(ser.Serialize(ctx.Report) + "\n");
        using (Stream stdout = Console.OpenStandardOutput()) {
            stdout.Write(utf8, 0, utf8.Length);
            stdout.Flush();
        }
        return ctx.Report.ContainsKey("ok") && Convert.ToBoolean(ctx.Report["ok"]) ? 0 : 1;
    }

    static void WriteStdoutJson(object report) {
        var ser = new JavaScriptSerializer();
        WriteUtf8Line(Console.OpenStandardOutput(), ser.Serialize(report));
    }

    static void WriteUtf8Line(Stream stream, string message) {
        using (stream) {
            byte[] utf8 = Encoding.UTF8.GetBytes(message + "\n");
            stream.Write(utf8, 0, utf8.Length);
            stream.Flush();
        }
    }

    static string FormatHexColor(Color c) {
        return String.Format("#{0:X2}{1:X2}{2:X2}", c.R, c.G, c.B);
    }

    static Dictionary<string, object> JsonSection(Dictionary<string, object> parent, string key) {
        object entry;
        return parent != null && parent.TryGetValue(key, out entry) ? entry as Dictionary<string, object> : null;
    }

    static bool SameJson(object left, object right) {
        var map = left as Dictionary<string, object>;
        var other = right as Dictionary<string, object>;
        if (map != null && other != null)
            return map.Count == other.Count && map.All(p => other.ContainsKey(p.Key) && SameJson(p.Value, other[p.Key]));
        var list = left as System.Collections.IList;
        var items = right as System.Collections.IList;
        if (list != null && items != null)
            return list.Count == items.Count && Enumerable.Range(0, list.Count).All(i => SameJson(list[i], items[i]));
        return Equals(left, right);
    }

    static bool SameCompose(Dictionary<string, object> actual, object expected) {
        var ser = new JavaScriptSerializer();
        return SameJson(actual, ser.DeserializeObject(ser.Serialize(expected)));
    }

    static bool GeneratedCompose(Dictionary<string, object> actual) {
        // Infer the previous template without touching any path supplied by the file.
        var services = JsonSection(actual, "services");
        var web = JsonSection(services, "sciauto-web");
        var env = JsonSection(web, "environment");
        object entry;
        if (env == null || !web.TryGetValue("command", out entry)) return false;
        var command = entry as System.Collections.IList;
        if (command == null || command.Count < 4 || !web.TryGetValue("image", out entry)) return false;
        string version = Convert.ToString(entry).Split(':').Last();
        var match = Regex.Match(Convert.ToString(command[3]), @":-(\d+)}$");
        int port;
        if (!Int32.TryParse(match.Groups[1].Value, out port) || !web.TryGetValue("volumes", out entry)) return false;
        var volumes = entry as System.Collections.IList;
        if (volumes == null) return false;
        if (env.TryGetValue("SCIAUTO_DIST_DIR", out entry) && Equals(entry, RendererMount)) env.Remove("SCIAUTO_DIST_DIR");
        if (env.TryGetValue("SCIAUTO_HOST_PAIR", out entry) && Equals(entry, "/run/sciauto-host-pair")) env.Remove("SCIAUTO_HOST_PAIR");
        web["volumes"] = volumes.Cast<object>().Where(v =>
            !Convert.ToString(v).EndsWith(":" + RendererMount + ":ro", StringComparison.Ordinal) &&
            !Convert.ToString(v).EndsWith(":/run/sciauto-host-pair:ro", StringComparison.Ordinal)).ToArray();
        var roles = CanonicalRoles.Where(r => r == "workbench" || services.ContainsKey("sciauto-" + RoleSuffix[r])).ToList();
        return SameCompose(actual, BuildLocalComposeObject(roles, version, port));
    }

    static bool ComposeMatches(string path, object expected, Dictionary<string, object> profile) {
        if (!File.Exists(path)) return false;
        try {
            var actual = ReadJson(path);
            if (SameCompose(actual, expected)) return true;
            object hash;
            if ((profile.TryGetValue("composeSHA256", out hash) && Equals(hash, Digest(path))) ||
                GeneratedCompose(actual)) return false;
        } catch (ArgumentException) {
        } catch (InvalidOperationException) { }
        throw new IOException("Compose 文件包含自定义内容或已损坏，已保留原件。请先检查并备份 " + path);
    }

    static bool RefreshDockerCompose(string path, Dictionary<string, object> profile, List<string> roles,
                                     string version, string dist, string pair, bool mountsChanged) {
        var expected = BuildLocalComposeObject(roles, version, SavedPort(profile), dist, pair);
        if (ComposeMatches(path, expected, profile) && !mountsChanged) return false;
        CommitDockerConfiguration(path, expected, profile);
        return true;
    }

    static Dictionary<string, object> ReconcileProfileAfterDockerEnsure(string profilePath, Dictionary<string, object> initialProfile, bool didBuild, string latestDist, out bool distChanged) {
        var current = didBuild ? ReadDockerProfile(profilePath) : initialProfile;
        string recordedDist = current.ContainsKey("localDistDir") ? Convert.ToString(current["localDistDir"]) : "";
        distChanged = !String.Equals(recordedDist ?? "", latestDist ?? "", StringComparison.OrdinalIgnoreCase);
        if (distChanged) current["localDistDir"] = latestDist ?? "";
        return current;
    }

    static bool VerifyPostBuildProfilePreservationSelfTest() {
        string tempProfile = Path.Combine(Path.GetTempPath(), "sciauto-profile-selftest-" + Guid.NewGuid().ToString("N") + ".json");
        try {
            var staleInMemory = new Dictionary<string, object> {
                { "schemaVersion", 1 },
                { "mode", "local-docker" },
                { "version", "1.0.0" },
                { "applicationCommit", "stale_old_commit_000" },
                { "wheelSHA256", "0000" },
                { "roles", new List<string> { "web", "paper-mcp", "science-runner", "typesetter" } },
                { "imagesBuilt", true },
                { "localDistDir", "C:\\old-renderer-dist" }
            };
            var freshlyBuiltOnDisk = new Dictionary<string, object> {
                { "schemaVersion", 1 },
                { "mode", "local-docker" },
                { "version", "1.0.0" },
                { "applicationCommit", "fresh_v10_commit_999" },
                { "wheelSHA256", "f9f9" },
                { "roles", new List<string> { "web", "paper-mcp", "science-runner", "typesetter" } },
                { "imagesBuilt", true },
                { "localDistDir", "C:\\new-renderer-dist-a" }
            };
            WriteJson(tempProfile, freshlyBuiltOnDisk);
            bool distChanged;
            var refreshed = ReconcileProfileAfterDockerEnsure(tempProfile, staleInMemory, true, "C:\\new-renderer-dist-b", out distChanged);
            PublishProfile(tempProfile, refreshed);
            var persisted = ReadJson(tempProfile);
            var targetManifest = new Dictionary<string, object> {
                { "version", "1.0.0" },
                { "applicationCommit", "fresh_v10_commit_999" },
                { "wheelSHA256", "f9f9" }
            };
            return distChanged
                && Convert.ToString(persisted["applicationCommit"]) == "fresh_v10_commit_999"
                && Convert.ToString(persisted["wheelSHA256"]) == "f9f9"
                && Convert.ToString(persisted["localDistDir"]) == "C:\\new-renderer-dist-b"
                && !ProfileNeedsDockerRebuild(persisted, targetManifest);
        } catch {
            return false;
        } finally {
            try { if (File.Exists(tempProfile)) File.Delete(tempProfile); } catch { }
        }
    }

    static int RunTraySelfTest(string trayKey) {
        var routes = new List<string>();
        using (Icon ico = LoadAppIcon())
        using (ContextMenuStrip menu = BuildStudioTrayMenu(routes.Add, null, null, null, null, null, null))
        using (NotifyIcon ni = new NotifyIcon { Icon = ico, Text = FormatTrayTooltip(), ContextMenuStrip = menu, Visible = false })
        using (Form wiz = CreateStudioWizardForm(null)) {
            var top = menu.Items.OfType<ToolStripMenuItem>().Where(i => i.Available).ToList();
            var submenu = top.Single(i => i.HasDropDownItems);
            var nested = submenu.DropDownItems.OfType<ToolStripMenuItem>().ToList();
            var entries = top.Where(i => !i.HasDropDownItems).Concat(nested).ToList();
            var labels = entries.Select(i => i.Text).ToList();
            foreach (var item in entries)
                if (item.Tag is string && ((string)item.Tag).StartsWith("/")) item.PerformClick();
            var header = menu.Items.OfType<TrayHeader>().Single();
            int port;
            string mode;
            bool docker = ReadLocalEndpoint(out port, out mode) == "local-docker";
            header.UpdateService(IsLoopbackPortListening(port), mode, port);
            bool liveStatusProbed = header.Online.HasValue && header.Endpoint.EndsWith(port.ToString());
            string wizBgHex = FormatHexColor(wiz.BackColor);
            Panel firstCard = wiz.Controls.Find("setupBody", true).Single().Controls.OfType<Panel>().First(p => Equals(p.Tag, "studio-mode-card"));
            string cardBgHex = FormatHexColor(firstCard.BackColor);
            bool compact = top.Count == 9 && nested.Count == (docker ? 6 : 7) && labels.Count == (docker ? 14 : 15)
                && labels.Contains("项目目录") != docker && labels.All(t => !t.Contains("/"));

            var sampleUri = new Uri("http://127.0.0.1:56543/#tok_selftest");
            bool profileDrift = true;
            try {
                string profFile = Path.Combine(stateDir, "setup-profile.json");
                string compFile = Path.Combine(root, "components.json");
                if (File.Exists(profFile) && File.Exists(compFile)) {
                    profileDrift = ProfileNeedsDockerRebuild(ReadJson(profFile), ReadJson(compFile));
                }
            } catch { }
            bool postBuildPreserved = VerifyPostBuildProfilePreservationSelfTest();
            var report = new Dictionary<string, object> {
                { "ok", ico != null && ico.Width > 0 && ico.Height > 0 && compact && routes.Contains("/mission-control")
                    && routes.Distinct().Count() == routes.Count && liveStatusProbed && wizBgHex == "#171717"
                    && cardBgHex == "#212121" && ni.Text.Length <= 63 && !String.IsNullOrEmpty(desktopName) && postBuildPreserved },
                { "iconWidth", ico.Width },
                { "iconHeight", ico.Height },
                { "iconFilePresent", File.Exists(Path.Combine(root, "SCIAutoTray.ico")) },
                { "tooltip", ni.Text },
                { "tooltipLength", ni.Text.Length },
                { "liveHealthProbed", liveStatusProbed },
                { "serviceStatus", header.Text },
                { "menuTopCount", top.Count },
                { "workspaceMenuCount", nested.Count },
                { "menuActionCount", labels.Count },
                { "menuLabels", labels },
                { "workspaceRoutes", routes },
                { "wizardTheme", "dark-studio-" + wizBgHex },
                { "wizardCardBackColor", cardBgHex },
                { "routedLabUrl", BuildRoutedUrl(sampleUri, "/lab") },
                { "opensExternalBrowserByDefault", DefaultOpensExternalBrowser },
                { "desktopName", desktopName },
                { "desktopScopedIsolation", true },
                { "profileNeedsDockerRebuild", profileDrift },
                { "postBuildProfilePreserved", postBuildPreserved },
                { "mutexName", @"Local\SCIAutoTray-" + trayKey },
                { "wakeEventName", @"Local\SCIAutoTrayWake-" + trayKey }
            };
            WriteStdoutJson(report);
            return Convert.ToBoolean(report["ok"]) ? 0 : 1;
        }
    }

    static bool DockerServicesReady(IEnumerable<string> roles, string rows) {
        var required = new HashSet<string> { "sciauto-web" };
        foreach (string role in roles)
            if (role != "workbench") required.Add("sciauto-" + RoleSuffix[role]);
        var ready = new HashSet<string>();
        foreach (string row in rows.Split(new[] {'\r','\n'}, StringSplitOptions.RemoveEmptyEntries)) {
            var fields = row.Split('|');
            if (!required.Contains(fields[0])) continue;
            if (fields.Length != 3 || fields[1] != "running" || !ready.Add(fields[0])) return false;
            // Web has its own entry and port probes, so don't wait for Docker's first periodic TCP check.
            if (fields[2] != "healthy" && !(fields[0] == "sciauto-web" && fields[2] == "starting")) return false;
        }
        return ready.Count == required.Count;
    }

    // Desktop's port proxy can accept TCP before the container serves the workbench.
    // Probe the host mapping without a session token or following a redirect.
    static bool DockerWebReady(int port, bool requireBuiltIn) {
        var request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/");
        request.Proxy = null;
        request.AllowAutoRedirect = false;
        request.KeepAlive = false;
        request.Timeout = request.ReadWriteTimeout = 1800;
        try {
            using (var response = (HttpWebResponse)request.GetResponse()) {
                if (response.StatusCode != HttpStatusCode.OK ||
                    !String.Equals((response.ContentType ?? "").Split(';')[0].Trim(), "text/html", StringComparison.OrdinalIgnoreCase))
                    return false;
                if (!requireBuiltIn) return true;
                // The previous container can still be healthy if setup stopped before Compose applied the new files.
                using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8)) {
                    var prefix = new char[8192];
                    int count = reader.ReadBlock(prefix, 0, prefix.Length);
                    return new string(prefix, 0, count).Contains("/assets/sciauto-open-app.js");
                }
            }
        } catch (WebException e) {
            if (e.Response != null) e.Response.Close();
            return false;
        } catch (IOException) { return false; }
    }

    static Uri DockerEntry(string dockerBin, string endpoint, Dictionary<string,string> volumes,
                           int port, IEnumerable<string> roles, string[] compose, bool requireBuiltIn = false) {
        if (!IsLoopbackPortListening(port)) return null;
        string rows = RunDocker(dockerBin, endpoint, volumes, port.ToString(), true, null,
            compose.Concat(new[] {"ps", "--format", "{{.Service}}|{{.State}}|{{.Health}}"}).ToArray());
        if (!DockerServicesReady(roles,rows) || !DockerWebReady(port, requireBuiltIn)) return null;
        string entry = RunDocker(dockerBin, endpoint, volumes, port.ToString(), true, null,
            compose.Concat(new[] {"exec", "-T", "sciauto-web", "cat", "/home/sciauto/.sciauto-runtime/browser-url"}).ToArray());
        Uri url;
        return Uri.TryCreate(entry, UriKind.Absolute, out url) && url.Scheme == "http" &&
            url.Host == "127.0.0.1" && url.Port == port && url.UserInfo.Length == 0 &&
            url.Fragment.Length > 1 ? url : null;
    }

    static int SavedPort(Dictionary<string, object> profile) {
        return profile.ContainsKey("port") ? Convert.ToInt32(profile["port"]) : (int)AccountPort();
    }

    static int LaunchPort(Dictionary<string, object> profile) {
        string supplied = Environment.GetEnvironmentVariable("SCIAUTO_WEB_PORT");
        return !String.IsNullOrEmpty(supplied) ? (int)DefaultUserPort() : SavedPort(profile);
    }

    static Uri EnsureBackendReady(bool verify = false, Action<string> phase = null) {
        hostPairWarning = null;
        string profilePath = Path.Combine(stateDir, "setup-profile.json");
        if (!File.Exists(profilePath))
            throw new IOException("尚未完成 SCIAuto 本地环境配置，请先运行 SCIAuto.exe --configure。");
        var profile = ReadJson(profilePath);
        string mode = SavedMode(profile);
        if (mode == "local-python") {
            string runnerPy = ConfiguredPython(profile, "无法启动本机工作台");
            // Python reads the current port under the lock. Explicit environment overrides are inherited.
            int? legacyPort = profile.ContainsKey("port") ? (int?)null : LaunchPort(profile);
            string stdout = RunPythonSetup(runnerPy, "start-python", "启动本机工作台失败", new[] { "--runtime", root }, legacyPort);
            string lastLine = stdout.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries).LastOrDefault() ?? "";
            Uri url;
            if (!Uri.TryCreate(lastLine, UriKind.Absolute, out url) || url.Scheme != "http" || url.Host != "127.0.0.1" || url.Fragment.Length <= 1)
                throw new IOException("本机工作台返回的引导链接无效。");
            return url;
        }

        using (AcquireLocalServiceLock())
            return EnsureDockerLocked(profilePath, ReadDockerProfile(profilePath), verify,phase);
    }

    static Uri ApplyPendingCompose(string profilePath, Dictionary<string, object> profile,
                                    Func<Uri> ready, Action up) {
        bool pendingCompose = profile.ContainsKey("pendingCompose") && Convert.ToBoolean(profile["pendingCompose"]);
        if (!pendingCompose) {
            Uri existing = ready();
            if (existing != null) return existing;
        }
        up();
        if (pendingCompose) {
            var applied = new Dictionary<string, object>(profile);
            applied.Remove("pendingCompose");
            PublishProfile(profilePath, applied);
        }
        return null;
    }

    const string InstallCheckHelp = "科研环境验收未通过。请检查 Docker 服务、可用空间和组件设置后重试。";

    static Dictionary<string,object> AcceptanceReport(string stdout) {
        try {
            var report = new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(stdout);
            if (report != null && JsonSection(report, "checks") != null) return report;
        } catch (ArgumentException) { }
          catch (InvalidOperationException) { }
        throw new IOException(InstallCheckHelp);
    }

    static string InstallationFailure(string stdout) {
        // Never surface raw helper output or external process diagnostics.
        var checks = JsonSection(AcceptanceReport(stdout),"checks");
        foreach (string key in new[] {"pair","bridge","paper","python","r","plot","typst","latex",
                                       "workspace","integrity","cleanup","probe","docker","workbench"}) {
            object state;
            if (!checks.TryGetValue(key, out state) || Equals(state, "ok") || Equals(state, "unconfigured")) continue;
            if (key == "pair" || key == "bridge")
                return "宿主配对验收未通过。请检查配对目录的读取权限、宿主服务和证书，然后重试。";
            return "验收项目 " + key + " 未通过。请检查相应容器、可用空间和构建日志后重试。";
        }
        return InstallCheckHelp;
    }

    static bool ValidReceipt(string stdout, List<string> roles, bool requirePair) {
        var report = AcceptanceReport(stdout);
        object ok;
        if (!report.TryGetValue("ok", out ok) || !Equals(ok,true)) return false;
        var checks = JsonSection(report,"checks");
        var required = new List<string> {"docker","workbench","workspace","integrity","cleanup"};
        if (roles.Contains("paper")) required.Add("paper");
        if (roles.Contains("science")) required.AddRange(new[] {"python","r","plot"});
        if (roles.Contains("typesetter")) required.AddRange(new[] {"typst","latex"});
        object pair, bridge;
        if (requirePair || !checks.TryGetValue("pair",out pair) || !Equals(pair,"unconfigured") ||
                           !checks.TryGetValue("bridge",out bridge) || !Equals(bridge,"unconfigured"))
            required.AddRange(new[] {"pair","bridge"});
        return required.All(k => checks.ContainsKey(k) && Equals(checks[k],"ok"));
    }

    static void VerifyInstallation(string path, Dictionary<string,object> profile, Dictionary<string,object> manifest,
                                   List<string> roles, int port, string docker, string endpoint, bool verify) {
        if (!verify && !profile.ContainsKey("pendingAcceptance")) return;
        bool pair = RequiresHostPair(profile);
        string python = HostPython(SelectedHostPython(profile), allowBundled:true);
        if (python == null) {
            if (verify || pair) throw new IOException(MissingHostPython);
            hostPairWarning = MissingHostPython + " 科研环境尚未验收，请在设置中选择宿主解释器后重启。";
            LogStartup(hostPairWarning);
            return;
        }
        string helper = Path.Combine(root,"installation_check.py");
        VerifyHelper(manifest,helper,"installationCheckSHA256");
        var args = new List<string> {"-ISB","-X","utf8",helper,"--project",project,"--port",port.ToString(),
            "--roles",String.Join(",",roles),"--docker-bin",docker,"--docker-host",endpoint};
        if (pair) args.Add("--require-pair");
        string output = RunPythonTool(python,args,"acceptance",InstallCheckHelp,null);
        if (!ValidReceipt(output,roles,pair)) throw new IOException(InstallationFailure(output));
        if (profile.Remove("pendingAcceptance")) {
            profile.Remove("pendingCompose");
            PublishProfile(path,profile);
        }
    }

    static Uri EnsureDockerLocked(string profilePath, Dictionary<string, object> profile, bool verify = false,
                                  Action<string> phase = null) {
        if (phase != null) phase("正在检查 Docker 和本地镜像…");
        int port = LaunchPort(profile);
        // Mode B: local-docker (100% locally built images, zero ghcr.io cloud pulls)
        string dockerBin = FindDocker(true);
        string endpoint = VerifyLocalDockerEngine(dockerBin);
        var volumes = ReadVolumeBindings(dockerBin, endpoint);

        var roles = NormalizeRoles(null, profile);

        string mirror = profile.ContainsKey("mirror") ? Convert.ToString(profile["mirror"]) : "official";
        var manifest = ReadJson(Path.Combine(root, "components.json"));
        string version = Convert.ToString(manifest["version"]);
        var pending = DockerBuildPlan(profile, manifest, roles, tag => DockerLabels(dockerBin, endpoint, tag));
        bool needBuild = pending.Count > 0 || ProfileNeedsDockerRebuild(profile, manifest);
        if (needBuild) {
            ConfigureDockerLocked(roles, mirror, port, profile.ContainsKey("projectsDir") ? Convert.ToString(profile["projectsDir"]) : null,
                true, null, pending, profile, new DockerOptions { Python=SelectedHostPython(profile), Phase=phase });
        }

        string composeFile = Path.Combine(stateDir, "compose.active.json");
        string latestDist = ResolveStaticDist();
        bool distChanged;
        profile = ReconcileProfileAfterDockerEnsure(profilePath, profile, needBuild, latestDist, out distChanged);
        string recordedPair = profile.ContainsKey("hostPairDir") ? Convert.ToString(profile["hostPairDir"]) : "";
        string latestPair = needBuild ? recordedPair : TryEnsureHostPairMount(SelectedHostPython(profile), null);
        if (String.IsNullOrWhiteSpace(latestPair)) latestPair = null;
        GuardHostPair(profile, false, latestPair);
        bool pairChanged = !String.Equals(recordedPair ?? "", latestPair ?? "", StringComparison.OrdinalIgnoreCase);
        if (pairChanged) profile["hostPairDir"] = latestPair ?? "";
        // An interrupted write can leave any generated service or mount from a different profile.
        RefreshDockerCompose(composeFile, profile, roles, version, latestDist, latestPair, distChanged || pairChanged);
        var compose = new[] { "compose", "--env-file", Path.Combine(root,"desktop.env"), "-f", composeFile, "-p", project };
        var up = new List<string>(compose) { "up", "-d", "--no-build", "--pull", "never" };
        if (phase != null) phase("正在连接工作台与科研服务…");
        Uri existing = ApplyPendingCompose(profilePath, profile,
            () => DockerEntry(dockerBin,endpoint,volumes,port,roles,compose, String.IsNullOrWhiteSpace(latestDist)),
            () => RunDocker(dockerBin, endpoint, volumes, port.ToString(), false, null, up.ToArray()));
        var wait = Stopwatch.StartNew();
        while (existing == null && wait.Elapsed.TotalSeconds < 90) {
            existing = DockerEntry(dockerBin,endpoint,volumes,port,roles,compose);
            if (existing == null) Thread.Sleep(1000);
        }
        if (existing == null)
            throw new IOException("工作台或所选组件仍未就绪。请在 Docker Desktop 中查看容器状态后重试。");
        if (phase != null && (verify || profile.ContainsKey("pendingAcceptance")))
            phase("正在用合成数据验收所选组件，完成后将自动打开…");
        VerifyInstallation(profilePath,profile,manifest,roles,port,dockerBin,endpoint,verify);
        return existing;
    }

    static void StopConfiguredBackend() {
        string profilePath = Path.Combine(stateDir, "setup-profile.json");
        if (File.Exists(profilePath)) {
            var profile = ReadJson(profilePath);
            if (SavedMode(profile) == "local-python") {
                string python = ConfiguredPython(profile, "无法停止本机工作台");
                RunPythonSetup(python, "stop-python", "未能停止本机工作台，请检查服务状态");
                return;
            }
        }
        using (AcquireLocalServiceLock()) {
            if (File.Exists(profilePath)) ReadDockerProfile(profilePath);
            StopDockerLocked();
        }
    }

    static void StopDockerLocked() {
        bool pairStopped = TryStopHostPairDaemon();
        string composeFile = Path.Combine(stateDir, "compose.active.json");
        if (File.Exists(composeFile)) {
            string dockerBin = FindDocker(true);
            string endpoint = VerifyLocalDockerEngine(dockerBin);
            var volumes = ReadVolumeBindings(dockerBin, endpoint);
            RunDocker(dockerBin, endpoint, volumes, null, false, null,
                "compose", "--env-file", Path.Combine(root, "desktop.env"), "-f", composeFile, "-p", project, "down");
        }
        if (!pairStopped) throw new IOException("未确认宿主模型配对已停止。请检查宿主 Python 和配对服务状态后重试。");
    }

    [STAThread] static int Main(string[] args) {
        try { SetProcessDPIAware(); } catch { }
        RegisterWebView2SearchPath();
        // A trial must never enter installation, tray discovery or recovery.
        if (Trial.Requested(args)) return Trial.Run(args);
        return RunDesktopMain(args);
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static int RunDesktopMain(string[] args) {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);

        bool quiet = args.Any(a => a == "--quiet");
        bool openBrowser = args.Any(a => a == "--open-browser");
        bool devTools = args.Any(a => a == "--devtools");
        bool check = args.Length == 1 && args[0] == "--check";
        bool stop = args.Length == 1 && args[0] == "--stop";
        bool noTray = args.Any(a => a == "--no-tray");
        bool trayMinimized = args.Any(a => a == "--tray-minimized");
        bool traySelfTest = args.Length == 1 && args[0] == "--tray-self-test";
        bool windowSelfTest = args.Any(a => a == "--window-self-test") && args.All(a => a == "--window-self-test" || a == "--devtools");
        bool configure = args.Any(a => a == "--configure" || a == "--setup" || a.StartsWith("--mode=", StringComparison.OrdinalIgnoreCase));

        try {
            root = AppDomain.CurrentDomain.BaseDirectory;
            stateDir = Environment.GetEnvironmentVariable("SCIAUTO_DESKTOP_STATE")
                ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SCIAuto", "state");
            desktopName = GetCurrentDesktopName();
            string sid = WindowsIdentity.GetCurrent().User.Value;
            string trayKey;
            using (var hash = SHA256.Create()) {
                project = "sciauto-desktop-" + BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(sid)), 0, 6).Replace("-", "").ToLowerInvariant();
                string stateToken = sid + "|" + Path.GetFullPath(stateDir).ToLowerInvariant() + "|" + desktopName.ToLowerInvariant();
                trayKey = BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(stateToken)), 0, 6).Replace("-", "").ToLowerInvariant();
            }
            currentTrayKey = trayKey;

            if (args.Contains("--download-memory")) return DownloadMemoryCommand(args, quiet);
            if (traySelfTest) return RunTraySelfTest(trayKey);
            if (windowSelfTest) return RunWindowSelfTest(devTools);

            if (stop) {
                StopConfiguredBackend();
                try {
                    EventWaitHandle existingStop;
                    if (EventWaitHandle.TryOpenExisting(@"Local\SCIAutoTrayStop-" + trayKey, out existingStop)) {
                        using (existingStop) existingStop.Set();
                    }
                } catch { }
                return 0;
            }
            if (configure) {
                string mode = null, rolesCsv = null, mirror = "official", pyPath = null, libDir = null;
                int port = 0;
                bool deferBuild = args.Any(a => a == "--defer-build");
                bool fromSource = args.Contains("--build-from-source");
                bool hindsight = args.Contains("--include-memory") || args.Contains("--include-hindsight");
                if (fromSource) mirror = null;
                foreach (string a in args) {
                    if (a.StartsWith("--mode=")) mode = a.Substring("--mode=".Length).Trim();
                    else if (a.StartsWith("--roles=")) rolesCsv = a.Substring("--roles=".Length).Trim();
                    else if (a.StartsWith("--mirror=")) mirror = a.Substring("--mirror=".Length).Trim();
                    else if (a.StartsWith("--python=")) pyPath = a.Substring("--python=".Length).Trim();
                    else if (a.StartsWith("--library=")) libDir = a.Substring("--library=".Length).Trim();
                    else if (a.StartsWith("--port=")) {
                        port = Int32.Parse(a.Substring("--port=".Length).Trim());
                        if (port < 1024 || port > 65535) throw new ArgumentException("无效的本机端口。");
                    }
                }
                if (hindsight && !fromSource || fromSource && (mode != "local-docker" || deferBuild || rolesCsv != null))
                    throw new ArgumentException("请使用 --mode=local-docker --build-from-source 立即构建全部镜像。");
                if (quiet || !String.IsNullOrEmpty(mode)) {
                    string resolvedMode = String.IsNullOrEmpty(mode) ? "local-python" : mode;
                    if (resolvedMode == "local-python") ConfigureLocalPython(pyPath, port, libDir, null);
                    else if (resolvedMode == "local-docker")
                        ConfigureLocalDocker(String.IsNullOrWhiteSpace(rolesCsv) ? null : NormalizeRoles(rolesCsv),
                            mirror, port == 0 && !fromSource ? (int)DefaultUserPort() : port, libDir, !deferBuild, null,
                            String.IsNullOrWhiteSpace(pyPath) && !fromSource ? null :
                            new DockerOptions { Python = pyPath, FromSource = fromSource, Hindsight = hindsight });
                    else throw new ArgumentException("不支持的部署模式: " + resolvedMode);
                    return 0;
                }
                return ShowSetupWizardDialog() == SetupResult.Cancelled ? 1 : 0;
            }
            foreach (string a in args) {
                if (a != "--check" && a != "--no-tray" && a != "--tray-minimized" && a != "--open-browser" && a != "--devtools")
                    throw new ArgumentException("支持的参数为 --configure、--check、--stop、--no-tray、--tray-minimized、--open-browser、--devtools、--tray-self-test 或 --window-self-test。");
            }

            if (check) {
                EnsureBackendReady(true);
                return 0;
            }
            if (noTray) {
                if (!File.Exists(Path.Combine(stateDir, "setup-profile.json"))) {
                    var setup = ShowSetupWizardDialog();
                    if (setup != SetupResult.Configured) return setup == SetupResult.Saved ? 0 : 1;
                }
                Uri directUrl = EnsureBackendReady();
                if (directUrl == null) return 1;
                if (openBrowser) {
                    OpenBrowserRoute(directUrl, "/");
                    return 0;
                }
                using (Icon ico = LoadAppIcon())
                using (var win = new StudioDesktopWindow(ico, false, true, devTools)) {
                    win.ConfigureEnvironment = target => ShowSetupWizardDialog(target, win);
                    win.InstallDependency = id => ShowProvisionDialog(id, win);
                    win.ShowAndNavigate(directUrl, "/", false);
                    Application.Run(win);
                }
                return 0;
            }

            bool createdNew;
            using (var singleInstanceMutex = new Mutex(true, @"Local\SCIAutoTray-" + trayKey, out createdNew)) {
                if (!createdNew) {
                    LogStartup("Existing desktop instance detected for trayKey=" + trayKey + ", signaling wakeEvent.");
                    for (int attempt = 0; attempt < 20; attempt++) {
                        try {
                            EventWaitHandle existingWake;
                            if (EventWaitHandle.TryOpenExisting(@"Local\SCIAutoTrayWake-" + trayKey, out existingWake)) {
                                using (existingWake) existingWake.Set();
                                return 0;
                            }
                        } catch { }
                        Thread.Sleep(150);
                    }
                    return 0;
                }

                LogStartup("Starting primary desktop host (trayMinimized=" + trayMinimized + ", openBrowser=" + openBrowser + ")");
                var sharedWake = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\SCIAutoTrayWake-" + trayKey);
                var sharedStop = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\SCIAutoTrayStop-" + trayKey);

                string profilePath = Path.Combine(stateDir, "setup-profile.json");
                bool savedOnly = false;
                if (!File.Exists(profilePath) && !trayMinimized) {
                    var setup = ShowSetupWizardDialog();
                    if (setup == SetupResult.Cancelled) {
                        sharedWake.Dispose();
                        sharedStop.Dispose();
                        return 1;
                    }
                    savedOnly = setup == SetupResult.Saved;
                }

                using (var ctx = new TrayAppContext(trayMinimized || savedOnly, openBrowser, devTools, sharedWake, sharedStop)) {
                    Application.Run(ctx);
                }
                return 0;
            }
        } catch (Exception ex) {
            LogStartup("Fatal exception in RunDesktopMain: " + ex.ToString());
            if (check || quiet || stop || traySelfTest || windowSelfTest) {
                if (Console.IsErrorRedirected) WriteUtf8Line(Console.OpenStandardError(), ex.Message);
                else Console.Error.WriteLine(ex.Message);
            } else MessageBox.Show(ex.Message, "SCIAuto", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
