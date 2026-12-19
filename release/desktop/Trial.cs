using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static partial class Desktop {
    // This mode owns one temporary directory, one process and one window.
    // No installation profile, global tray key, external URL launcher or recovery ticket.
    sealed class Trial {
        const string Title = "SCIAuto · 隔离试用";
        const string Prefix = "SCIAuto-trial-";
        const string Choice = "--python=";
        readonly bool check;
        string phase = "arguments";
        string folder, parent, revision, wheel;
        readonly string ownerId = Guid.NewGuid().ToString("N");
        Process backend;
        Uri session;
        bool serverStopped, temporaryRemoved;
        TrialWindow window;

        Trial(bool checkOnly) { check = checkOnly; }

        internal static bool Requested(string[] args) {
            return args.Any(a => a.StartsWith("--trial", StringComparison.OrdinalIgnoreCase));
        }

        static bool LocalPath(string path) {
            if (!Regex.IsMatch(path, @"\A[A-Za-z]:[\\/]") || path.IndexOf(':',2) >= 0 ||
                new DriveInfo(path.Substring(0,1)).DriveType != DriveType.Fixed) return false;
            // Check ancestors from the drive down before reading any descendant.
            // A junction on a fixed disk can redirect even an absolute path.
            try {
                var full = Path.GetFullPath(path);
                string current = Path.GetPathRoot(full);
                foreach (string part in full.Substring(current.Length).Split(new[]{'\\'}, StringSplitOptions.RemoveEmptyEntries)) {
                    current = Path.Combine(current,part);
                    if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0) return false;
                }
                return true;
            } catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
        }

        internal static string Parse(string[] args) {
            if (args.Length != 2 || !args.Any(a => a == "--trial" || a == "--trial-check")) return null;
            var choice = args.FirstOrDefault(a => a.StartsWith(Choice, StringComparison.Ordinal));
            if (choice == null) return null;
            var path = choice.Substring(Choice.Length);
            if (!LocalPath(path) || !String.Equals(Path.GetFileName(path), "python.exe", StringComparison.OrdinalIgnoreCase))
                return null;
            return File.Exists(path) ? Path.GetFullPath(path) : null;
        }

        internal static Uri ParseSession(string line) {
            Uri address;
            if (!Regex.IsMatch(line ?? "", @"\Ahttp://127\.0\.0\.1:[1-9][0-9]{3,4}/#[A-Za-z0-9_-]{43}\z"))
                return null;
            return Uri.TryCreate(line, UriKind.Absolute, out address) && address.Port >= 1024 ? address : null;
        }

        internal static string Identity(object value, int size) {
            var text = value as string;
            return text != null && text.Length == size && text != new String('0',size) &&
                Regex.IsMatch(text, @"\A[0-9a-f]+\z") ? text : null;
        }

        internal static bool SameOrigin(Uri origin, string url) {
            Uri uri;
            return Uri.TryCreate(url, UriKind.Absolute, out uri) && uri.Scheme == "http" &&
                uri.Host == origin.Host && uri.Port == origin.Port && uri.UserInfo.Length == 0;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern bool CreateDirectoryW(string name, IntPtr attributes);

        void CreateSession() {
            parent = Path.GetFullPath(Path.GetTempPath());
            if (!LocalPath(parent)) throw new IOException();
            string path = Path.Combine(parent, Prefix + Guid.NewGuid().ToString("N"));
            if (!CreateDirectoryW(path, IntPtr.Zero) || !LocalPath(path)) throw new IOException();
            folder = path;
            using (var file = new StreamWriter(new FileStream(Path.Combine(path, ".owner"), FileMode.CreateNew)))
                file.Write(ownerId);
            stateDir = Directory.CreateDirectory(Path.Combine(path, "state")).FullName;
            Directory.SetCurrentDirectory(path);
        }

        // Drop inherited credentials, proxies, runtime overrides and other application settings
        // in this trial process before starting either Python or the WebView2 process tree.
        void PrivateEnvironment(string python) {
            var keep = new HashSet<string>(new[] { "SYSTEMROOT", "WINDIR", "COMSPEC", "PROCESSOR_ARCHITECTURE",
                "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "NUMBER_OF_PROCESSORS" }, StringComparer.OrdinalIgnoreCase);
            foreach (string key in Environment.GetEnvironmentVariables().Keys)
                if (!keep.Contains(key)) Environment.SetEnvironmentVariable(key, null);
            string profile = Directory.CreateDirectory(Path.Combine(folder, "home")).FullName;
            string temp = Directory.CreateDirectory(Path.Combine(folder, "tmp")).FullName;
            foreach (string k in new[] { "HOME","USERPROFILE","SCIAUTO_HOME" }) Environment.SetEnvironmentVariable(k, profile);
            foreach (string k in new[] { "TEMP","TMP" }) Environment.SetEnvironmentVariable(k, temp);
            foreach (string k in new[] { "LOCALAPPDATA","APPDATA" })
                Environment.SetEnvironmentVariable(k, Directory.CreateDirectory(Path.Combine(profile, k)).FullName);
            Environment.SetEnvironmentVariable("PATH", Environment.SystemDirectory + ";" + Path.GetDirectoryName(python));
            Environment.SetEnvironmentVariable("SCIAUTO_PYTHON", python);
            Environment.SetEnvironmentVariable("SCIAUTO_DESKTOP_STATE", stateDir);
            Environment.SetEnvironmentVariable("SCIAUTO_BIND_HOST", "127.0.0.1");
        }

        void Launch(string python) {
            string script = Path.Combine(root, "trial_server.py");
            string components = Path.Combine(root, "components.json");
            if (!LocalPath(script) || !LocalPath(components) || !LocalPath(python)) throw new IOException();
            var manifest = ReadJson(components);
            object field;
            if (manifest.TryGetValue("wheel",out field)) {
                var name = field as string;
                if (String.IsNullOrEmpty(name) || name != Path.GetFileName(name) ||
                    !LocalPath(Path.Combine(root,name))) throw new InvalidDataException();
            }
            if (manifest.TryGetValue("applicationCommit",out field)) revision = Identity(field,40);
            if (manifest.TryGetValue("wheelSHA256",out field)) wheel = Identity(field,64);
            // Deny replacement while validating the script and bootstrapping its listener.
            using (File.OpenRead(script)) {
                if (!Equals(manifest["trialServerSHA256"], Digest(script))) throw new InvalidDataException();
                phase = "backend";
                var info = new ProcessStartInfo(python, "-I -B -S -X utf8 " + Quote(script) + " " + Quote(folder)) {
                    WorkingDirectory=folder, UseShellExecute=false, CreateNoWindow=true,
                    RedirectStandardInput=true, RedirectStandardOutput=true, RedirectStandardError=true
                };
                backend = Process.Start(info);
                // The pipe is private. Never echo bootstrap data or backend diagnostics.
                backend.StandardError.BaseStream.CopyToAsync(Stream.Null);
                var first = backend.StandardOutput.ReadLineAsync();
                if (!first.Wait(45000)) throw new TimeoutException();
                session = ParseSession(first.Result);
                if (session == null || backend.HasExited) throw new InvalidDataException();
            }
        }

        void StopServer() {
            if (backend == null) return;
            using (backend) {
                try { backend.StandardInput.Close(); } catch (IOException) { }
                if (backend.WaitForExit(15000)) serverStopped = backend.ExitCode == 0;
                else if (!backend.HasExited) {
                    backend.Kill();
                    backend.WaitForExit(5000);
                }
            }
        }

        internal static bool OwnsSession(string parent, string path, string expected) {
            if (!LocalPath(path)) return false;
            var dir = new DirectoryInfo(path);
            var guard = new FileInfo(Path.Combine(path,".owner"));
            if (!Regex.IsMatch(dir.Name, @"\ASCIAuto-trial-[a-f0-9]{32}\z") || !dir.Exists) return false;
            if (!String.Equals(Path.Combine(parent, dir.Name), dir.FullName, StringComparison.OrdinalIgnoreCase)) return false;
            if ((dir.Attributes & FileAttributes.ReparsePoint) != 0 || !guard.Exists) return false;
            return (guard.Attributes & FileAttributes.ReparsePoint) == 0 &&
                guard.Length == expected.Length && File.ReadAllText(guard.FullName) == expected;
        }

        static void RemoveContents(DirectoryInfo dir, string guard) {
            if ((dir.Attributes & FileAttributes.ReparsePoint) != 0) throw new IOException();
            foreach (var item in dir.EnumerateFileSystemInfos()) {
                if ((item.Attributes & FileAttributes.ReparsePoint) != 0) throw new IOException();
                if (item.FullName == guard) continue;
                if (item is DirectoryInfo) RemoveContents((DirectoryInfo)item, guard);
                item.Delete();
            }
        }

        void Clean() {
            if (folder == null) return;
            Directory.SetCurrentDirectory(root);
            string guard = Path.Combine(folder,".owner");
            bool empty = false;
            for (int i=0; i<50; ++i) {
                try {
                    if (!empty) {
                        if (!OwnsSession(parent, folder, ownerId)) return;
                        using (File.OpenRead(guard)) RemoveContents(new DirectoryInfo(folder), guard);
                        File.Delete(guard);
                        empty = true;
                    }
                    if (!LocalPath(folder)) return;
                    Directory.Delete(folder, false);
                    temporaryRemoved = true;
                    break;
                } catch (IOException) { System.Threading.Thread.Sleep(100); }
            }
        }

        void Start(string[] args) {
            string python = Parse(args);
            if (python == null) throw new ArgumentException();
            root = AppDomain.CurrentDomain.BaseDirectory;
            phase = "isolation";
            CreateSession();
            PrivateEnvironment(python);
            phase = "package";
            Launch(python);
            phase = "window";
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (window = new TrialWindow(this)) Application.Run(window);
        }

        int Report(bool finished) {
            var ok = finished && serverStopped && temporaryRemoved && window != null &&
                window.ProfileClosed && window.Ready && (!check ||
                (window.Reused && window.Workflow && window.History && window.IdentityMatched));
            if (check || phase == "arguments") WriteStdoutJson(new {
                @checked = ok, phase = ok ? "complete" : phase, workspace = window != null && window.Ready,
                workflow = window != null && window.Workflow, windowReused = window != null && window.Reused,
                experimentHistory = window != null && window.History,
                releaseIdentity = window != null && window.IdentityMatched,
                applicationCommit = revision, wheelSHA256 = wheel,
                profileClosed = window != null && window.ProfileClosed, serverStopped, temporaryRemoved
            });
            else if (!ok) MessageBox.Show("隔离试用未能正常完成。请检查试用包、本机 Python 和 WebView2。\n阶段 " +
                phase + (temporaryRemoved || folder == null ? "" : "\n临时目录未清理，请在关闭程序后检查 " + folder),
                Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return ok ? 0 : 1;
        }

        sealed class TrialWindow : Form {
            readonly Trial trial;
            readonly WebView2 view;
            readonly ContextMenuStrip menu = new ContextMenuStrip();
            readonly NotifyIcon tray;
            readonly Timer watch = new Timer { Interval = 500 };
            readonly Stopwatch elapsed = Stopwatch.StartNew();
            readonly TaskCompletionSource<bool> closed = new TaskCompletionSource<bool>();
            bool closing;
            internal bool Ready, Workflow, History, IdentityMatched, Reused, ProfileClosed;
            protected override bool ShowWithoutActivation { get { return trial.check; } }

            internal TrialWindow(Trial owner) {
                trial = owner;
                Text = Title + "（关闭至托盘 · 退出后清空，重开不保留 · 禁止导入和下载）";
                Icon = LoadAppIcon();
                BackColor = Color.FromArgb(23,23,23);
                MinimumSize = new Size(960,640);
                var area = Screen.PrimaryScreen.WorkingArea;
                Size = new Size(Math.Min(1440,area.Width-40), Math.Min(900,area.Height-40));
                StartPosition = FormStartPosition.CenterScreen;
                if (trial.check) { Opacity = 0; ShowInTaskbar = false; }
                view = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor };
                Controls.Add(view);
                tray = BuildTray();
                watch.Tick += (s,e) => Monitor();
                Shown += async (s,e) => await Open();
                FormClosing += (s,e) => {
                    if (closing || e.CloseReason != CloseReason.UserClosing) return;
                    e.Cancel = true;
                    Hide();
                };
                Disposed += (s,e) => {
                    watch.Dispose();
                    tray.Dispose();
                    menu.Dispose();
                    Icon.Dispose();
                };
            }

            NotifyIcon BuildTray() {
                var labels = CreateUiFont(9.5f, FontStyle.Regular);
                var icons = new Font("Segoe MDL2 Assets",11f);
                menu.Disposed += (s,e) => { labels.Dispose(); icons.Dispose(); };
                int row = Math.Max(36, labels.Height*2);
                var size = new Size(row*7,row);
                StudioMenu.Style(menu,labels,row/6);
                menu.Items.Add(new StudioMenuItem("打开试用工作台", "\uE8A7", null, icons, size, RestoreWindow));
                menu.Items.Add(new StudioMenuItem("退出并清空试用", "\uE8BB", null, icons, size, ExitTrial));
                var icon = new NotifyIcon { Text=Title, Icon=Icon, ContextMenuStrip=menu, Visible=!trial.check };
                icon.DoubleClick += (s,e) => RestoreWindow();
                return icon;
            }

            void RestoreWindow() {
                if (closing) return;
                Show();
                if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
                if (!trial.check) Activate();
            }

            void Monitor() {
                if (trial.backend.HasExited) { trial.phase = "backend-exited"; Stop(); }
                else if ((trial.check || !Ready) && elapsed.ElapsedMilliseconds > 65000) Stop();
            }

            void ExitTrial() {
                if (!trial.check && MessageBox.Show(this, "退出后本次试用数据将被清空。是否继续？", Title,
                    MessageBoxButtons.OKCancel, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) != DialogResult.OK)
                    return;
                trial.phase = "shutdown";
                Stop();
            }

            async void Stop() {
                if (closing) return;
                closing = true;
                watch.Stop();
                tray.Visible = false;
                await Task.Yield();
                try {
                    bool connected = view.CoreWebView2 != null;
                    view.Dispose();
                    if (connected) {
                        await Task.WhenAny(closed.Task, Task.Delay(15000));
                        ProfileClosed = closed.Task.IsCompleted;
                    }
                } finally { Close(); }
            }

            const string LimitFiles = @"(() => {
              const deny=e=>{e.preventDefault();e.stopImmediatePropagation()};
              for(const kind of ['dragenter','dragover','drop']) addEventListener(kind,deny,true);
              addEventListener('paste',e=>{if(e.clipboardData?.files?.length)deny(e)},true);
              addEventListener('click',e=>{if(e.target?.matches?.('input[type=file]'))deny(e)},true);
              const picker=HTMLInputElement.prototype.showPicker;
              if(picker) HTMLInputElement.prototype.showPicker=function(){
                if(this.type!=='file')return picker.call(this);
              };
              for(const name of ['showOpenFilePicker','showSaveFilePicker','showDirectoryPicker'])
                Object.defineProperty(window,name,{value:undefined});
            })();";

            void Restrict(CoreWebView2 core) {
                core.Settings.AreDefaultContextMenusEnabled = false;
                core.Settings.AreDevToolsEnabled = false;
                core.Settings.AreBrowserAcceleratorKeysEnabled = false;
                core.Settings.IsWebMessageEnabled = false;
                core.Settings.IsStatusBarEnabled = false;
                core.Settings.IsGeneralAutofillEnabled = false;
                core.Settings.IsPasswordAutosaveEnabled = false;
                core.NewWindowRequested += (s,e) => e.Handled = true;
                core.DownloadStarting += (s,e) => { e.Cancel = true; e.Handled = true; };
                core.LaunchingExternalUriScheme += (s,e) => e.Cancel = true;
                core.PermissionRequested += (s,e) => e.State = CoreWebView2PermissionState.Deny;
                core.NavigationStarting += (s,e) => e.Cancel = !SameOrigin(trial.session,e.Uri);
                core.FrameNavigationStarting += (s,e) => e.Cancel = true;
                core.AddWebResourceRequestedFilter("*",CoreWebView2WebResourceContext.All);
                core.WebResourceRequested += (s,e) => {
                    if (!SameOrigin(trial.session,e.Request.Uri))
                        e.Response = core.Environment.CreateWebResourceResponse(null,403,"Forbidden","");
                };
                core.Environment.BrowserProcessExited += (s,e) => closed.TrySetResult(true);
            }

            async Task Open() {
                try {
                    watch.Start();
                    ApplyImmersiveTitleBar(Handle, true);
                    var profile = Path.Combine(stateDir, "webview2", "profile");
                    var options = new CoreWebView2EnvironmentOptions("--disable-background-networking --disable-sync");
                    var env = await CoreWebView2Environment.CreateAsync(null,profile,options);
                    if (closing) return;
                    await view.EnsureCoreWebView2Async(env);
                    if (closing) return;
                    if (!String.Equals(Path.GetFullPath(env.UserDataFolder),profile,StringComparison.OrdinalIgnoreCase))
                        throw new InvalidOperationException();
                    view.AllowExternalDrop = false;
                    CoreWebView2 core = view.CoreWebView2;
                    Restrict(core);
                    await core.AddScriptToExecuteOnDocumentCreatedAsync(LimitFiles);
                    trial.phase = "workspace";
                    core.Navigate(trial.session.AbsoluteUri);
                    await Until(core, @"!location.hash && !window.sciautoDesktop
                        && document.querySelector('.sciauto-workspace-switcher')?.textContent.includes('SCIAuto 隔离试用')
                        && !!document.querySelector('[data-task-pill][data-active=true]')");
                    Ready = true;
                    if (trial.check) await Check(core);
                } catch (Exception) { Stop(); }
            }

            async Task Until(CoreWebView2 core, string predicate) {
                while (!closing) {
                    if (await core.ExecuteScriptAsync(predicate) == "true") return;
                    await Task.Delay(100);
                }
                throw new TimeoutException();
            }

            async Task Check(CoreWebView2 core) {
                trial.phase = "reopen";
                await core.ExecuteScriptAsync("window.__trialReuse=true");
                Close();
                if (Visible) throw new InvalidOperationException();
                menu.Items[0].PerformClick();
                if (!Visible || await core.ExecuteScriptAsync("window.__trialReuse") != "true")
                    throw new InvalidOperationException();
                Reused = true;
                trial.phase = "workflow";
                await core.ExecuteScriptAsync("document.querySelector('[data-workspace-nav=\"/lab\"]').click()");
                await Until(core, @"!!document.querySelector('[data-surface=lab] [data-dag-node=sample]') &&
                                    !!document.querySelector('[data-surface=lab] [data-dag-node=notes]') &&
                                    !!document.querySelector('[data-surface=lab] [data-experiment-action=open]')");
                Workflow = true;
                trial.phase = "history";
                await core.ExecuteScriptAsync("document.querySelector('[data-surface=lab] [data-experiment-action=open]').click()");
                await Until(core, @"document.querySelector('[data-experiment-history=true]')?.textContent.includes('暂无实验版本')");
                History = true;
                await Release(core);
                menu.Items[1].PerformClick();
            }

            async Task Release(CoreWebView2 core) {
                trial.phase = "release";
                await core.ExecuteScriptAsync("document.querySelector('[data-workspace-nav=\"/settings\"]').click()");
                const string about = "Array.from(document.querySelectorAll('[data-surface=settings] [role=tab]'))" +
                    ".find(tab => tab.textContent.trim() === '关于与更新')";
                await Until(core, "!!" + about);
                await core.ExecuteScriptAsync(about + ".click()");
                await Until(core, "!!document.querySelector('[data-release-trial=true]')");
                if (trial.revision == null || trial.wheel == null) {
                    trial.phase = "identity-missing";
                    throw new InvalidDataException();
                }
                trial.phase = "identity";
                await Until(core, "document.querySelector('[data-release-fingerprint=applicationCommit]')?.textContent==='" +
                    trial.revision + "' && document.querySelector('[data-release-fingerprint=wheelSha256]')?.textContent==='" +
                    trial.wheel + "'");
                IdentityMatched = true;
            }
        }

        internal static int Run(string[] args) {
            var trial = new Trial(args.Contains("--trial-check") || !args.Contains("--trial"));
            bool finished = false;
            try {
                trial.Start(args);
                finished = trial.phase == "shutdown";
            } catch (Exception) { } // Only fixed stage names cross the trial boundary.
            finally {
                try { trial.StopServer(); } catch (Exception) { finished = false; }
                try { trial.Clean(); } catch (Exception) { finished = false; }
            }
            return trial.Report(finished);
        }
    }
}
