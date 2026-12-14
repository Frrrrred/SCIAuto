using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static partial class Desktop {
    // The document supplies an ID only. Neither a package path nor an argument
    // received from the web view is ever passed to a process.
    sealed class Package {
        internal readonly string Title, Scope, Name, Digest;
        internal readonly Uri Source;
        internal readonly int Bytes;

        internal Package(string title, string scope, string url, int bytes, string digest) {
            Title = title;
            Scope = scope;
            Source = new Uri(url);
            Name = Uri.UnescapeDataString(Path.GetFileName(Source.AbsolutePath));
            Bytes = bytes;
            Digest = digest;
        }
    }

    static readonly Dictionary<string, Package> Packages = new Dictionary<string, Package>(StringComparer.Ordinal) {
        { "r", new Package("R 4.6.2", "安装到 SCIAuto 工具目录，仅供当前用户使用。",
            "https://cran.r-project.org/bin/windows/base/old/4.6.2/R-4.6.2-win.exe",
            91363600, "b0b0053baa1963b6d8a28c9642d50107ef9ce2f41c8b9a90e952846c8918b38a") },
        { "docker", new Package("Docker Desktop 4.102.0", "按当前用户安装。首次启动需自行确认许可，运行还需 WSL 2。",
            "https://desktop.docker.com/win/main/amd64/247973/Docker%20Desktop%20Installer.exe",
            605010864, "2316010b90643b9b762b57bb3b1711994a1b508478513d24cb63d6b24a9e2862") },
        { "typst", new Package("Typst 0.15.2", "仅安装到 SCIAuto 管理的 Python 虚拟环境。",
            "https://files.pythonhosted.org/packages/58/69/c30e8d8fdad3532f730a71f6f251028050f4c09d042da2d52123b73e21f8/typst-0.15.2-cp39-abi3-win_amd64.whl",
            29629447, "98b69d80bf15ce36528b89e68a83a5af130071865f0bf96e24c118fa114592ec") },
        { "xelatex", new Package("TinyTeX · XeLaTeX", "解压到 SCIAuto 工具目录，保留已有 TeX 环境。",
            "https://github.com/rstudio/tinytex-releases/releases/download/v2026.12.04/TinyTeX-v2026.12.04.zip",
            247208730, "9f9bcabca00fa0a776cb709c090176baf8cf1e210ec4cd23d13ead35ba24cf97") }
    };

    static string ToolRoot {
        get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SCIAuto"); }
    }

    // Never accept a file or command from the page. In particular, a docker.exe
    // on PATH can be a standalone CLI and does not identify a desktop install.
    static string DockerProgram(string directory) {
        if (String.IsNullOrEmpty(directory) || !Path.IsPathRooted(directory)) return null;
        string path = Path.Combine(directory,"Docker Desktop.exe");
        return File.Exists(path) ? path : null;
    }

    static string DesktopProgram() {
        return DockerProgram(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                   "Programs","DockerDesktop")) ??
               DockerProgram(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"Docker","Docker"));
    }

    // System32\wsl.exe can be the Windows bootstrapper even without an installed
    // WSL package. Do not invoke it or infer a working engine from its presence.
    static string ReadWslVersion(string programFiles) {
        if (String.IsNullOrEmpty(programFiles)) return "";
        string file = Path.Combine(programFiles,"WSL","wsl.exe");
        try {
            if (!File.Exists(file)) return "";
            var v = FileVersionInfo.GetVersionInfo(file);
            if (v.FileMajorPart <= 0) return "";
            return new Version(v.FileMajorPart,v.FileMinorPart,v.FileBuildPart,v.FilePrivatePart).ToString();
        } catch (IOException) { return ""; }
        catch (UnauthorizedAccessException) { return ""; }
        catch (System.ComponentModel.Win32Exception) { return ""; }
    }

    static object DockerFirstRun() {
        return new { desktop=DesktopProgram()!=null,
            wsl=ReadWslVersion(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles)) };
    }

    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
    struct TrustFile {
        internal uint size;
        [MarshalAs(UnmanagedType.LPWStr)] internal string file;
        internal IntPtr handle, subject;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct TrustData {
        internal uint size;
        internal IntPtr policy, client;
        internal uint ui, revocation, choice;
        internal IntPtr file;
        internal uint action;
        internal IntPtr state, url;
        internal uint flags, context;
        internal IntPtr signature;
    }
    [DllImport("wintrust.dll",ExactSpelling=true)]
    static extern int WinVerifyTrust(IntPtr owner, ref Guid policy, ref TrustData data);

    static bool TrustedDockerProgram(string path) {
        var policy=new Guid("00AAC56B-CD44-11d0-8CC2-00C04FC295EE");
        var file=new TrustFile { size=(uint)Marshal.SizeOf(typeof(TrustFile)), file=path };
        var data=new TrustData {
            size=(uint)Marshal.SizeOf(typeof(TrustData)), ui=2, choice=1, // No UI, verify a file.
            flags=0x1000, // WTD_CACHE_ONLY_URL_RETRIEVAL, no external certificate requests.
            file=Marshal.AllocHGlobal((int)file.size)
        };
        try {
            Marshal.StructureToPtr(file,data.file,false);
            if (WinVerifyTrust(new IntPtr(-1),ref policy,ref data)!=0) return false;
            var cert=new X509Certificate2(X509Certificate.CreateFromSignedFile(path));
            return cert.GetNameInfo(X509NameType.SimpleName,false).TrimEnd('.')=="Docker Inc";
        } finally {
            Marshal.DestroyStructure(data.file,typeof(TrustFile));
            Marshal.FreeHGlobal(data.file);
        }
    }

    static SetupResult OpenDockerDesktop(IWin32Window owner) {
        string path=DesktopProgram();
        if (path==null) return SetupResult.Unavailable;
        if (MessageBox.Show(owner, "打开 Docker Desktop 并启动本机引擎？\n首次启动请自行阅读并确认许可。SCIAuto 不会修改 WSL 设置。",
                "打开 Docker Desktop",MessageBoxButtons.OKCancel,MessageBoxIcon.Question,
                MessageBoxDefaultButton.Button2)!=DialogResult.OK) return SetupResult.Cancelled;
        using (var locked=File.OpenRead(path)) {
            if (!TrustedDockerProgram(path)) return SetupResult.Unavailable;
            using (var process=Process.Start(new ProcessStartInfo(path) {
                WorkingDirectory=Path.GetDirectoryName(path),UseShellExecute=false
            })) return process==null ? SetupResult.Error : SetupResult.Opened;
        }
    }

    static string ManagedInterpreter() {
        var profile = ReadJson(Path.Combine(stateDir, "setup-profile.json"));
        object mode, managed, executable;
        if (profile.TryGetValue("mode", out mode) && "local-python".Equals(mode) &&
            profile.TryGetValue("managedVenv", out managed) && true.Equals(managed) &&
            profile.TryGetValue("venvPython", out executable) && executable is string) {
            string python = Path.GetFullPath((string)executable);
            var live = ReadJson(Path.Combine(stateDir, "local-server.json"));
            object running;
            if (!live.TryGetValue("venvPython", out running) ||
                !String.Equals(python, running as string, StringComparison.OrdinalIgnoreCase))
                throw new IOException("运行中的 Python 已变化。请重启工作台后再安装。");
            string parent = Path.GetDirectoryName(Path.GetFullPath(stateDir));
            string venv = Path.GetDirectoryName(Path.GetDirectoryName(python));
            if (Regex.IsMatch(Path.GetFileName(venv), @"\Avenv(?:-[0-9a-f]{16})?\z") &&
                String.Equals(parent, Path.GetDirectoryName(venv), StringComparison.OrdinalIgnoreCase) &&
                String.Equals(python, Path.Combine(venv, "Scripts", "python.exe"), StringComparison.OrdinalIgnoreCase) &&
                File.Exists(python) && File.Exists(Path.Combine(venv, "pyvenv.cfg")))
                return python;
        }
        throw new IOException("请先在运行环境中配置由 SCIAuto 管理的本机 Python。");
    }

    static void VerifyPackage(Package pin, Stream input) {
        if (input.Length == pin.Bytes) {
            using (var sha = SHA256.Create()) {
                input.Position = 0;
                var actual = BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "");
                if (String.Equals(actual, pin.Digest, StringComparison.OrdinalIgnoreCase)) return;
            }
        }
        throw new InvalidDataException("安装包校验失败，已停止安装。请重新下载或选择指定版本。");
    }

    static void TransferPackage(Package pin, Stream source, Stream file, CancellationToken cancel, IProgress<int> progress) {
        var buffer = new byte[131072];
        int count, last = -1;
        while ((count = source.Read(buffer, 0, buffer.Length)) > 0) {
            cancel.ThrowIfCancellationRequested();
            if (file.Length + count > pin.Bytes) throw new InvalidDataException("安装包大小不符。");
            file.Write(buffer, 0, count);
            int percent = (int)(file.Length * 100 / pin.Bytes);
            if (percent != last) progress.Report(last = percent);
        }
    }

    static void FetchPackage(Package pin, string local, Stream file, CancellationToken cancel, IProgress<int> progress) {
        if (local != null) {
            using (var source = File.OpenRead(local)) TransferPackage(pin, source, file, cancel, progress);
            return;
        }
        if ((int)ServicePointManager.SecurityProtocol != 0)
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
        var request = (HttpWebRequest)WebRequest.Create(pin.Source);
        request.UserAgent = "SCIAuto-Desktop";
        request.Timeout = request.ReadWriteTimeout = 30000;
        // GitHub release assets are served through a signed HTTPS redirect.
        request.AllowAutoRedirect = pin.Source.Host == "github.com";
        using (var response = ManagedPython.Connect(request, cancel))
        using (cancel.Register(request.Abort))
        using (var source = response.GetResponseStream()) {
            if (response.ResponseUri.Scheme != Uri.UriSchemeHttps || response.StatusCode != HttpStatusCode.OK ||
                (response.ContentLength >= 0 && response.ContentLength != pin.Bytes))
                throw new InvalidDataException("下载异常，请重试或选择本地安装包。");
            TransferPackage(pin, source, file, cancel, progress);
        }
    }

    static SetupResult RunInstaller(string path, string args) {
        var info = new ProcessStartInfo(path, args) {
            WorkingDirectory = Path.GetDirectoryName(path), UseShellExecute = false, CreateNoWindow = true
        };
        using (var proc = Process.Start(info)) {
            proc.WaitForExit();
            if (proc.ExitCode == 3010) return SetupResult.Restart;
            if (proc.ExitCode != 0) throw new IOException("安装程序返回代码 " + proc.ExitCode + "。请检查磁盘空间和安装权限。");
            return SetupResult.Installed;
        }
    }

    static void InstallTinyTeX(string path, string tools) {
        string stage = Path.Combine(tools, ".tex-" + Guid.NewGuid().ToString("N"));
        try {
            ZipFile.ExtractToDirectory(path, stage);
            string folder = Path.Combine(stage, "TinyTeX");
            if (!File.Exists(Path.Combine(folder, "bin", "windows", "xelatex.exe")))
                throw new IOException("安装包缺少 XeLaTeX。");
            Directory.Move(folder, Path.Combine(tools, "TinyTeX"));
        } finally {
            if (Directory.Exists(stage)) Directory.Delete(stage, true);
        }
    }

    static bool HasRscript(string r) {
        return File.Exists(Path.Combine(r, "bin", "Rscript.exe")) ||
            File.Exists(Path.Combine(r, "bin", "x64", "Rscript.exe"));
    }

    static SetupResult ApplyPackage(string id, string path, string python) {
        string tools = Path.Combine(ToolRoot, "tools");
        switch (id) {
            case "r":
                string r = Path.Combine(tools, "R");
                if (!HasRscript(r)) {
                    var result = RunInstaller(path, "/CURRENTUSER /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /NOICONS " +
                        "/MERGETASKS=\"!desktopicon,!quicklaunchicon,!recordversion,!associate\" /DIR=" + Quote(r));
                    if (result == SetupResult.Restart) return result;
                }
                if (!HasRscript(r))
                    throw new IOException("未找到 Rscript。请在环境管理中检查现有 R 目录。");
                break;
            case "xelatex":
                if (!File.Exists(Path.Combine(tools, "TinyTeX", "bin", "windows", "xelatex.exe")))
                    InstallTinyTeX(path, tools);
                break;
            case "typst":
                if (python != ManagedInterpreter()) throw new IOException("环境已变化，请重新打开工作台。");
                RunInstaller(python, "-I -m ensurepip");
                return RunInstaller(python, "-I -m pip --isolated --disable-pip-version-check --require-virtualenv " +
                    "install --no-index --only-binary=:all: --no-deps " + Quote(path));
            case "docker":
                if (FindDocker(false) == null) {
                    var result = RunInstaller(path, "install --user --quiet");
                    if (result == SetupResult.Restart) return result;
                    if (FindDocker(false) == null) throw new IOException("尚未找到 Docker 客户端。请检查 Docker Desktop 安装状态。");
                }
                break;
            default: throw new ArgumentException("不支持此组件。");
        }
        return SetupResult.Installed;
    }

    static string ApplyingStatus(string id) {
        switch (id) {
            case "xelatex": return "正在解压 TinyTeX，完成后自动复检 XeLaTeX。";
            case "r": return "正在安装 R，完成后自动复检 Rscript。";
            case "docker": return "正在安装 Docker Desktop，完成后自动复检客户端和引擎。";
            default: return "正在为工作台安装 Typst，完成后自动复检。";
        }
    }

    static async Task<SetupResult> ProvisionAsync(string id, string local, CancellationToken cancel,
            IProgress<int> progress, Action verifying, Action applying) {
        var pin = Packages[id];
        string python = id == "typst" ? ManagedInterpreter() : null;
        string tex = Path.Combine(ToolRoot, "tools", "TinyTeX");
        if (id == "xelatex" && Directory.Exists(tex) && !File.Exists(Path.Combine(tex, "bin", "windows", "xelatex.exe")))
            throw new IOException(@"请先将 %LOCALAPPDATA%\SCIAuto\tools 内不完整的 TinyTeX 文件夹改名，再重试。");
        string work = Path.Combine(ToolRoot, "packages", Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(work);
        string path = Path.Combine(work, pin.Name);
        try {
            await Task.Run(() => {
                using (var file = new FileStream(path, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None)) {
                    FetchPackage(pin, local, file, cancel, progress);
                }
            });
            cancel.ThrowIfCancellationRequested();
            verifying();
            // Keep the same file locked against writes throughout verification and installation.
            using (var file = File.OpenRead(path)) {
                await Task.Run(() => VerifyPackage(pin, file));
                cancel.ThrowIfCancellationRequested();
                applying();
                return await Task.Run(() => ApplyPackage(id, path, python));
            }
        } finally {
            try { Directory.Delete(work, true); }
            catch (IOException) { LogStartup("安装包暂时被占用，保留在 " + work); }
        }
    }

    static Label ToolLine(Form form, string text, int y, int height, bool heading = false) {
        var line = new Label {
            Text = text, UseMnemonic = false, Bounds = new Rectangle(26, y, 460, height),
            Font = new Font("Microsoft YaHei UI", heading ? 15f : 9.5f, heading ? FontStyle.Bold : FontStyle.Regular),
            ForeColor = heading ? Color.White : Color.FromArgb(206, 206, 206)
        };
        form.Controls.Add(line);
        return line;
    }

    static SetupResult ShowProvisionDialog(string id, IWin32Window owner) {
        Package pin;
        if (!Packages.TryGetValue(id, out pin)) return SetupResult.Unavailable;
        string cached = Path.Combine(ToolRoot, "packages", pin.Name);
        string local = File.Exists(cached) ? cached : null;
        var result = SetupResult.Cancelled;
        using (var ticker = new System.Windows.Forms.Timer { Interval = 1000 })
        using (var dialog = new Form {
            Text = "SCIAuto · 补充依赖", StartPosition = FormStartPosition.CenterParent,
            MaximizeBox = false, MinimizeBox = false, FormBorderStyle = FormBorderStyle.FixedDialog,
            BackColor = Color.FromArgb(23,23,23), ClientSize = new Size(512, 318),
            AutoScaleDimensions = new SizeF(96, 96), AutoScaleMode = AutoScaleMode.Dpi
        }) {
            ToolLine(dialog, pin.Title, 20, 36, true);
            ToolLine(dialog, pin.Scope, 64, 46);
            ToolLine(dialog, pin.Source.Host + "    ·    " + (pin.Bytes / 1048576.0).ToString("0.0") + " MB    ·    SHA-256 校验", 115, 26);
            var status = ToolLine(dialog, local == null ? pin.Name : "已找到本地安装包，将离线校验并安装。", 151, 56);
            var bar = new ProgressBar { Bounds = new Rectangle(28, 216, 456, 5), Visible = false };
            var watch = new Stopwatch();
            var elapsed = ToolLine(dialog, "", 260, 28);
            elapsed.Width = 190;
            elapsed.Visible = false;
            ticker.Tick += (s,e) => elapsed.Text = WaitTime(watch.Elapsed);
            var select = CreateStudioFlatButton("选择本地包…", new Point(28,250), new Size(132,40), false);
            var back = CreateStudioFlatButton("取消", new Point(226,250), new Size(98,40), false);
            var start = CreateStudioFlatButton(local == null ? "下载并安装" : "开始安装", new Point(336,250), new Size(148,40), true);
            dialog.Controls.AddRange(new Control[] { bar, select, back, start });
            dialog.CancelButton = back;
            back.DialogResult = DialogResult.None;
            CancellationTokenSource active = null;
            select.Click += (s,e) => {
                using (var picker = new OpenFileDialog { Title = "选择 " + pin.Name, FileName = pin.Name,
                        Filter = pin.Title + "|" + pin.Name + "|所有文件|*.*" }) {
                    if (picker.ShowDialog(dialog) != DialogResult.OK) return;
                    local = picker.FileName;
                    status.Text = Path.GetFileName(local);
                    start.Text = "开始安装";
                }
            };
            back.Click += (s,e) => {
                if (active == null) dialog.Close();
                else active.Cancel();
            };
            dialog.FormClosing += (s,e) => {
                if (active == null) return;
                e.Cancel = true;
                if (back.Enabled) active.Cancel();
            };
            start.Click += async (s,e) => {
                if (active != null) return;
                active = new CancellationTokenSource();
                var attempt = active;
                start.Enabled = select.Visible = false;
                watch.Restart();
                elapsed.Text = WaitTime(TimeSpan.Zero);
                elapsed.Visible = true;
                ticker.Start();
                start.Text = "准备中…";
                back.Text = "取消";
                status.Text = local == null ? "正在连接 " + pin.Source.Host + "…" : "正在读取本地安装包…";
                bar.Style = ProgressBarStyle.Continuous;
                bar.Value = 0;
                bar.Visible = true;
                bool reading = true;
                var progress = new Progress<int>(percent => {
                    if (active != attempt || !reading) return;
                    bar.Value = percent;
                    status.Text = (local == null ? "正在下载 " : "正在读取 ") + pin.Title + "    " + percent + "%";
                });
                try {
                    result = await ProvisionAsync(id, local, active.Token, progress, () => {
                        reading = false;
                        bar.Style = ProgressBarStyle.Marquee;
                        status.Text = "正在核对 " + pin.Title + " 的 SHA-256 摘要…";
                        start.Text = "校验中…";
                    }, () => {
                        back.Visible = back.Enabled = false;
                        status.Text = ApplyingStatus(id);
                        start.Text = "安装中…";
                    });
                } catch (Exception ex) {
                    result = active.IsCancellationRequested ? SetupResult.Cancelled : SetupResult.Error;
                    status.Text = result == SetupResult.Cancelled ? "已取消，未安装。" : ex.Message;
                    if (result == SetupResult.Error) LogStartup("安装 " + pin.Title + " 失败 " + ex.Message);
                    if (ex is InvalidDataException) local = null;
                    bar.Visible = false;
                    start.Enabled = select.Visible = back.Visible = back.Enabled = true;
                    start.Text = local == null ? "重新下载" : "重试安装";
                    back.Text = "关闭";
                    return;
                } finally {
                    ticker.Stop();
                    elapsed.Visible = false;
                    active.Dispose();
                    active = null;
                }
                dialog.Close();
            };
            dialog.Shown += (s,e) => {
                ApplyImmersiveTitleBar(dialog.Handle, true);
                back.Focus();
            };
            dialog.ShowDialog(owner);
        }
        return result;
    }
}
