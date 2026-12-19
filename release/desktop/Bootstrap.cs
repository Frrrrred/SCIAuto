using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Windows.Forms;

internal sealed class InstallWindow : Form {
    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);

    static readonly Color Paper = Color.FromArgb(250, 250, 250);
    static readonly Color Ink = Color.FromArgb(23, 23, 23);
    static readonly Color Muted = Color.FromArgb(180, 180, 180);
    static readonly Color Border = Color.FromArgb(56, 56, 56);
    internal readonly Button Primary, Dismiss;
    readonly Button diagnostics;
    internal Button Quick { get; private set; }
    Func<Action<string>, int> quickAction;
    Func<Action<string>, int> retryAction;
    Action reviewRepair;
    bool migrationChoice;
    bool portable, updating;
    internal readonly Label Stage;
    Func<Action<string>, int> resume;
    readonly Label hint, elapsed;
    readonly ActivityLine activity = new ActivityLine();
    readonly Stopwatch clock = new Stopwatch();
    readonly System.Windows.Forms.Timer tick = new System.Windows.Forms.Timer { Interval = 66 };
    internal int Result { get; private set; }
    bool busy, finished, deferred;

    // MSI does not expose a percentage to the bootstrapper. A moving highlight
    // indicates activity without implying a completion estimate.
    sealed class ActivityLine : Panel {
        internal bool Running;
        internal ActivityLine() {
            DoubleBuffered = true;
            BackColor = Ink;
            Bounds = new Rectangle(0, 240, 548, 3);
        }

        protected override void OnPaint(PaintEventArgs e) {
            base.OnPaint(e);
            using (var pen = new Pen(Border)) e.Graphics.DrawLine(pen, 0, Height / 2, Width, Height / 2);
            if (!Running) return;
            int length = Width / 5;
            int offset = (int)((1 - Math.Cos(Environment.TickCount * Math.PI / 1600)) * (Width - length) / 2);
            e.Graphics.FillRectangle(Brushes.Gainsboro, offset, 0, length, Height);
        }
    }

    internal sealed class ActionButton : Button {
        readonly bool primary;
        public ActionButton(bool primary) {
            this.primary = primary;
            FlatStyle = FlatStyle.Flat;
            FlatAppearance.BorderSize = 0;
            Cursor = Cursors.Hand;
        }
        protected override void OnPaint(PaintEventArgs e) {
            var g = e.Graphics;
            g.Clear(Parent.BackColor);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            bool hover = Enabled && ClientRectangle.Contains(PointToClient(Cursor.Position));
            Color fill = !Enabled ? Border : primary ? (hover ? Color.Gainsboro : Paper) : (hover ? Border : Parent.BackColor);
            using (var path = new GraphicsPath())
            using (var brush = new SolidBrush(fill))
            using (var pen = new Pen(primary ? fill : Color.FromArgb(84, 84, 84))) {
                int d = Height / 3;
                path.AddArc(1, 1, d, d, 180, 90);
                path.AddArc(Width-d-2, 1, d, d, 270, 90);
                path.AddArc(Width-d-2, Height-d-2, d, d, 0, 90);
                path.AddArc(1, Height-d-2, d, d, 90, 90);
                path.CloseFigure();
                g.FillPath(brush, path);
                g.DrawPath(pen, path);
            }
            Color text = !Enabled ? Muted : primary ? Ink : Paper;
            TextRenderer.DrawText(g, Text, Font, ClientRectangle, text,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine);
            if (Focused && ShowFocusCues)
                ControlPaint.DrawFocusRectangle(g, Rectangle.Inflate(ClientRectangle, -5, -5), text, fill);
        }
    }

    Label Line(string text, int x, int y, int width, int height, Color color) {
        var label = new Label { Text = text, ForeColor = color, AutoEllipsis = true, UseMnemonic = false,
            TextAlign = ContentAlignment.MiddleLeft, Bounds = new Rectangle(x, y, width, height) };
        Controls.Add(label);
        return label;
    }

    internal InstallWindow(Func<Action<string>, int> install, float designDpi = 96f) {
        SuspendLayout();
        Result = 1602; // ERROR_INSTALL_USEREXIT
        Text = "安装 SCIAuto";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = new Font("Microsoft YaHei UI", 10);
        FormBorderStyle = FormBorderStyle.FixedSingle;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        BackColor = Ink;
        ClientSize = new Size(548, 324);
        Controls.Add(new PictureBox { Image = Icon.ToBitmap(), SizeMode = PictureBoxSizeMode.Zoom,
            Bounds = new Rectangle(30, 33, 46, 46) });
        Line("SCIAuto", 90, 19, 282, 42, Paper).Font = new Font("Segoe UI", 22, FontStyle.Bold);
        string version = typeof(Setup).Assembly.GetName().Version.ToString(3);
        Line("Windows x64   ·   " + version, 93, 63, 279, 24, Muted).Font = new Font("Segoe UI", 10);
        diagnostics = new ActionButton(false) {
            Name = "setupLoopback", Text = "本机连接诊断", Bounds = new Rectangle(388, 36, 132, 38), TabIndex = 3
        };
        diagnostics.Click += delegate { if (!busy) LoopbackDialog.Open(this, Setup.DesktopStateDirectory, null); };
        Controls.Add(diagnostics);
        Line("安装位置", 28, 106, 248, 24, Paper);
        Line("仅当前用户", 300, 106, 220, 24, Muted).TextAlign = ContentAlignment.MiddleRight;
        var path = Line(Setup.InstallDirectory, 30, 137, 488, 40, Paper);
        path.BackColor = Color.FromArgb(33, 33, 33);
        path.Padding = new Padding(10, 0, 10, 0);
        path.Font = new Font("Segoe UI", 10);
        Stage = Line("安装完成后将自动打开工作台设置。", 28, 185, 492, 24, Paper);
        Stage.AccessibleName = "安装状态";
        hint = Line("可选择本机 Python 或本地 Docker 运行环境。", 28, 210, 492, 24, Muted);
        hint.AccessibleName = "安装说明";
        elapsed = Line("", 28, 263, 256, 39, Muted);
        elapsed.AccessibleName = "已用时间";
        Controls.Add(activity);
        tick.Tick += delegate { RefreshWait(clock.Elapsed); };
        Disposed += delegate { tick.Dispose(); };
        Dismiss = new ActionButton(false) { Text = "取消", Bounds = new Rectangle(300, 263, 98, 39), TabIndex = 1 };
        Primary = new ActionButton(true) { Text = "安装", Bounds = new Rectangle(408, 263, 112, 39), TabIndex = 0 };
        Controls.AddRange(new Control[] { Dismiss, Primary });
        AcceptButton = Primary;
        CancelButton = Dismiss;
        Dismiss.Click += delegate {
            if (busy) return;
            if (!finished && resume!=null && reviewRepair!=null) { reviewRepair(); return; }
            if (finished) BeginInstall(retryAction ?? install);
            else Close();
        };
        Primary.Click += delegate {
            if (finished) Close();
            else if (!busy && resume==null && reviewRepair!=null) reviewRepair();
            else if (!busy) BeginInstall(resume ?? install);
        };
        // Assign fonts and bounds before enabling DPI scaling. Otherwise WinForms can scale a
        // label on each font change, then again when the suspended form resumes layout.
        AutoScaleDimensions = new SizeF(designDpi, designDpi);
        AutoScaleMode = AutoScaleMode.Dpi;
        ResumeLayout();
    }

    void Alternative(string title, Func<Action<string>, int> start) {
        if (busy || finished || Quick != null || resume != null) return;
        quickAction = start;
        Quick = new ActionButton(false) {
            Text = title, TabIndex = 2,
            Bounds = new Rectangle(elapsed.Left, Dismiss.Top, Primary.Width + 12, Dismiss.Height)
        };
        Controls.Remove(elapsed);
        Controls.Add(Quick);
        Quick.Click += delegate { if (!busy) BeginInstall(quickAction); };
    }

    internal void OfferQuick(Func<Action<string>, int> start) {
        Alternative("免安装使用", start);
        Stage.Text = "安装会创建快捷方式，便于日常使用。";
        hint.Text = "免安装使用会在安装包旁解压到 SCIAuto 文件夹。";
    }

    internal void OfferMigration(Func<Action<string>, int> keepMsi, string previous=null) {
        migrationChoice = updating = true;
        if (previous!=null) {
            Primary.Text = "迁移并更新";
            Stage.Text = "检测到旧版 MSI "+previous+"。迁移将保留项目和工作台配置。";
            hint.Text = "请先保存并退出 SCIAuto。取消可保留旧版。";
            return;
        }
        if (keepMsi==null) {
            Primary.Text = "继续迁移";
            Stage.Text = "上次迁移中断。将重新校验应用文件和旧版登记。";
            hint.Text = "请先退出 SCIAuto。项目与工作台配置将保留。";
            return;
        }
        Alternative("沿用 MSI",keepMsi);
        Primary.Text = "迁移并更新";
        Stage.Text = "从 MSI 迁移到当前用户安装，保留项目和配置。";
        hint.Text = "请先保存工作并退出。也可沿用原来的 MSI 更新方式。";
    }

    internal void BlockMigration(string reason) {
        finished=true;
        Result=1;
        Stage.Text=reason;
        hint.Text="已保留现有安装。请使用对应版本的安装包或联系管理员。";
        Dismiss.Visible=false;
        Primary.Text="关闭";
        CancelButton=Primary;
    }

    internal void OfferUpgrade() {
        updating = true;
        Primary.Text = "更新";
        Stage.Text = "检测到已安装的 SCIAuto，将更新应用文件。";
        hint.Text = "保留项目与工作台配置。请先保存工作并关闭旧窗口。";
    }

    internal void OfferRepair(Action review) {
        reviewRepair=review;
        if (resume!=null) {
            hint.Text="可直接继续配置工作台。需要恢复快捷方式时，选择修复安装。";
            Dismiss.Text="修复安装";
            CancelButton=null;
            return;
        }
        Primary.Text="检查并修复";
        Stage.Text="已登记同一发行包，可核对应用文件和快捷方式。";
        hint.Text="先预览差异。仅补回缺失的应用文件，不覆盖现有内容。";
    }

    internal void Repaired() {
        Result=0;
        Close();
    }

    internal void OfferResume(Func<Action<string>, int> configure) {
        if (busy || finished || IsDisposed) return;
        resume = configure;
        Stage.Text = "已安装相同版本，应用文件校验通过。";
        hint.Text = "可继续配置工作台。如需修复，请核对原始安装方式和安装包。";
        Primary.Text = "继续配置";
        Dismiss.Text = "关闭";
        CancelButton = Dismiss;
    }

    protected override bool ProcessCmdKey(ref Message msg, Keys keyData) {
        if (!busy && !finished && resume != null && keyData == Keys.Escape) {
            Close();
            return true;
        }
        return base.ProcessCmdKey(ref msg, keyData);
    }

    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        if (Environment.OSVersion.Version.Major < 6) return;
        int dark = 1;
        if (DwmSetWindowAttribute(Handle, 20, ref dark, 4) != 0)
            DwmSetWindowAttribute(Handle, 19, ref dark, 4);
    }

    protected override void OnFormClosing(FormClosingEventArgs e) {
        if (busy && e.CloseReason == CloseReason.UserClosing) e.Cancel = true;
        base.OnFormClosing(e);
    }

    protected override void OnLoad(EventArgs e) {
        base.OnLoad(e);
        FitToWorkArea(Screen.FromControl(this).WorkingArea);
    }

    internal void FitToWorkArea(Rectangle area) {
        // Windows can cap the outer window before OnLoad without resizing the scaled controls.
        int contentWidth = Math.Max(ClientSize.Width, Math.Max(Primary.Right + 12, activity.Right));
        int contentHeight = Math.Max(ClientSize.Height, Primary.Bottom + 12);
        if (Width <= area.Width && Height <= area.Height &&
            contentWidth == ClientSize.Width && contentHeight == ClientSize.Height) return;
        float scale = Math.Min(1f, Math.Min((area.Width - Width + ClientSize.Width) / (float)contentWidth,
                                          (area.Height - Height + ClientSize.Height) / (float)contentHeight));
        if (scale <= 0) return;
        Scale(new SizeF(scale, scale));
        ClientSize = new Size((int)(contentWidth * scale), (int)(contentHeight * scale));
        activity.Width = ClientSize.Width;
        foreach (Control c in Controls) {
            if (c is Label || c is Button)
                c.Font = new Font(c.Font.FontFamily, c.Font.Size * scale, c.Font.Style);
        }
        Location = new Point(area.Left + (area.Width - Width) / 2, area.Top + (area.Height - Height) / 2);
    }

    internal void RefreshWait(TimeSpan duration) {
        if (!clock.IsRunning) return;
        elapsed.Text = String.Format("已用时间  {0:00}:{1:00}", (long)duration.TotalMinutes, duration.Seconds);
        if (!portable && duration.TotalSeconds >= 30)
            hint.Text = "Windows 校验和安装可能需要几分钟。可最小化，请勿重复安装。";
        if (activity.Running) activity.Invalidate();
    }

    void StopActivity() {
        tick.Stop();
        if (!clock.IsRunning) return;
        RefreshWait(clock.Elapsed);
        clock.Stop();
        activity.Running = false;
        activity.Invalidate();
    }

    void ReportStage(string message) {
        Stage.Text = message;
        if (message == Setup.Configuring) {
            StopActivity();
            Primary.Text = "等待配置";
            hint.Text = "请在「SCIAuto · 工作台设置」窗口中继续。";
        }
        deferred = message == Setup.ConfigurationPending || message == Setup.PortableReady;
    }

    void FinishInstall(int result, Exception error) {
        StopActivity();
        busy = false;
        diagnostics.Enabled = true;
        finished = true;
        Result = result;
        if (Result == 3010) {
            Stage.Text = "请重启 Windows 以完成安装。";
            hint.Text = "重启后打开 SCIAuto 即可继续配置。";
            Primary.Text = "完成";
        } else if (Result == 0) {
            if (!deferred) { Close(); return; }
            hint.Text = portable ? "请打开安装包旁的 SCIAuto 文件夹，运行 SCIAuto.exe。"
                : "从开始菜单打开「配置 SCIAuto 环境」即可继续，无需重新安装。";
            Primary.Text = "完成";
        } else {
            ShowFailure(error);
        }
        Primary.Enabled = true;
        CancelButton = Primary;
        Primary.Focus();
    }

    void ShowFailure(Exception error) {
        if (error is LegacyMigration.SourceChanged) {
            BlockMigration(error.Message);
            return;
        }
        Stage.ForeColor = Color.FromArgb(255, 156, 151);
        Stage.Text = error == null ? "安装未完成。Windows Installer 错误代码 " + Result + "。" : error.Message;
        if (portable) {
            hint.Text = "请将安装包放到可写的空文件夹后重试，或重新打开安装包。";
            Dismiss.Text = "重试解压";
            Dismiss.Visible = true;
            Primary.Text = "关闭";
            return;
        }
        if (error is InvalidDataException || error is EndOfStreamException)
            hint.Text = "安装文件不完整或损坏，请重新下载安装包。";
        else if (Result == 1638)
            hint.Text = "已安装的版本与此安装包冲突，请核对版本后再安装。";
        else {
            hint.Text = Result == 1618 ? "请等待其他安装任务完成后重试。" : "请关闭正在运行的 SCIAuto 后重试。";
            Dismiss.Text = "重试";
            Dismiss.Visible = true;
        }
        Primary.Text = "关闭";
    }

    void BeginInstall(Func<Action<string>, int> install) {
        reviewRepair=null;
        bool continuing = install == resume;
        portable = !migrationChoice && quickAction != null && install == quickAction;
        retryAction = continuing ? null : install;
        if (Quick != null) {
            Quick.Dispose();
            Quick = null;
            Controls.Add(elapsed);
        }
        resume = null;
        busy = true;
        diagnostics.Enabled = false;
        finished = deferred = false;
        Result = 1602;
        CancelButton = null;
        Primary.Enabled = Dismiss.Visible = false;
        Primary.Text = portable ? "解压中…" : continuing ? "配置中…" :
            migrationChoice && install != quickAction ? "迁移中…" : updating ? "更新中…" : "安装中…";
        Stage.Text = "正在校验安装文件…";
        Stage.ForeColor = Paper;
        hint.Text = continuing ? "正在确认已安装的文件，无需重复安装。" : "安装后将打开工作台，首次使用会引导你配置环境。";
        if (updating) hint.Text = "将沿用原有项目目录和工作台配置。";
        if (portable) hint.Text = "完成后将打开工作台。下次从 SCIAuto 文件夹启动。";
        clock.Restart();
        activity.Running = SystemInformation.UIEffectsEnabled;
        RefreshWait(TimeSpan.Zero);
        tick.Start();
        var worker = new BackgroundWorker { WorkerReportsProgress = true };
        worker.DoWork += (s, e) => e.Result = install(message => worker.ReportProgress(0, message));
        worker.ProgressChanged += (s, e) => ReportStage((string)e.UserState);
        worker.RunWorkerCompleted += (s, e) => {
            worker.Dispose();
            FinishInstall(e.Error == null ? (int)e.Result : 1, e.Error);
        };
        worker.RunWorkerAsync();
    }
}

internal static partial class Setup {
    internal const string Configuring = "应用已安装。等待环境配置完成…";
    internal const string ConfigurationPending = "应用已安装，可稍后配置。";
    internal const string PortableReady = "解压完成，工作台未能自动打开。";

    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    [DllImport("msi.dll", CharSet = CharSet.Unicode)]
    static extern int MsiQueryProductState(string productCode);

    [DllImport("user32.dll")]
    static extern IntPtr GetThreadDesktop(uint threadId);
    [DllImport("kernel32.dll")]
    static extern uint GetCurrentThreadId();
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern bool GetUserObjectInformation(IntPtr handle, int index, StringBuilder buffer, int length, out int needed);

    internal static string InstallDirectory {
        get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "SCIAuto"); }
    }
    // Bootstrap and Desktop are compiled separately. Keep the Windows quoting rules in sync.
    static string Quote(string s) {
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

    internal static string WizardArguments(IEnumerable<string> args) {
        var flags = new[] { "--configure" }.Concat(args.Where(a => a != "--configure" && a != "--setup"));
        return String.Join(" ", flags.Select(Quote));
    }

    internal static string ReadEmbeddedProductCode() {
        object[] attrs = typeof(Setup).Assembly.GetCustomAttributes(typeof(AssemblyDescriptionAttribute), false);
        if (attrs != null && attrs.Length > 0) {
            string val = ((AssemblyDescriptionAttribute)attrs[0]).Description ?? "";
            if (val.StartsWith("{", StringComparison.Ordinal) && val.EndsWith("}", StringComparison.Ordinal)) return val;
        }
        return null;
    }

    static string GetCurrentDesktopName() {
        IntPtr desktop = GetThreadDesktop(GetCurrentThreadId());
        var name = new StringBuilder(256);
        int needed;
        return desktop != IntPtr.Zero && GetUserObjectInformation(desktop, 2, name, name.Capacity * 2, out needed)
            ? name.ToString() : null;
    }

    internal static string TrayStopEventName(string sid, string stateDir, string desktopName) {
        if (String.IsNullOrEmpty(desktopName)) return null;
        string token = sid + "|" + Path.GetFullPath(stateDir).ToLowerInvariant() + "|" + desktopName.ToLowerInvariant();
        using (var hash = SHA256.Create()) {
            byte[] digest = hash.ComputeHash(Encoding.UTF8.GetBytes(token));
            return @"Local\SCIAutoTrayStop-" + BitConverter.ToString(digest, 0, 6).Replace("-", "").ToLowerInvariant();
        }
    }

    internal static bool WaitForTrayExit(string mutexName, int timeoutMs) {
        var timer = Stopwatch.StartNew();
        // The next desktop process uses createdNew, so even our own wait
        // handle must be closed before it launches. Do not acquire the mutex.
        while (true) {
            Mutex existing;
            if (!Mutex.TryOpenExisting(mutexName, out existing)) return true;
            existing.Dispose();
            if (timer.ElapsedMilliseconds >= timeoutMs) return false;
            Thread.Sleep(80);
        }
    }

    internal static string DesktopStateDirectory {
        get {
            return Environment.GetEnvironmentVariable("SCIAUTO_DESKTOP_STATE")
                ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "SCIAuto", "state");
        }
    }

    static bool ServiceMayBeActive(string path) {
        try {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) return true;
            if (new FileInfo(path).Length > 65536) return true;
            var parser = new System.Web.Script.Serialization.JavaScriptSerializer();
            var record = parser.Deserialize<Dictionary<string,object>>(File.ReadAllText(path));
            object pid;
            if (record == null || !record.TryGetValue("pid", out pid) || !(pid is int) || (int)pid <= 0)
                return true;
            // A reused PID is ambiguous. Never signal or kill it.
            try { using (var process = Process.GetProcessById((int)pid)) return !process.HasExited; }
            catch (ArgumentException) { return false; }
        } catch (FileNotFoundException) { return false; }
          catch (DirectoryNotFoundException) { return false; }
          catch (Exception) { return true; }
    }

    internal static void RequireIdleForInstall(string state, string stopEvent) {
        const string busy = "无法确认工作台已停止，安装尚未写入。请保存成果、核对运行中的任务，从托盘停止服务并退出后再试。";
        if (String.IsNullOrEmpty(stopEvent)) throw new IOException(busy);
        EventWaitHandle active;
        if (EventWaitHandle.TryOpenExisting(stopEvent, out active)) {
            active.Dispose();
            throw new IOException(busy);
        }
        if (!WaitForTrayExit(stopEvent.Replace("SCIAutoTrayStop-", "SCIAutoTray-"), 0) ||
                ServiceMayBeActive(Path.Combine(state, "local-server.json")) ||
                ServiceMayBeActive(Path.Combine(state, "host-pair-daemon.json")))
            throw new IOException(busy);
    }

    static void CheckDesktopIdle(string desktopName) {
        string state = DesktopStateDirectory;
        RequireIdleForInstall(state, TrayStopEventName(WindowsIdentity.GetCurrent().User.Value, state, desktopName));
    }

    internal static bool InstalledForUser(string productCode, Func<string, int> query) {
        const int InstallStateDefault = 5;
        return !String.IsNullOrEmpty(productCode) && query(productCode) == InstallStateDefault;
    }

    internal static string InstallArguments(string target, bool update) {
        // Re-cache and reinstall every file for a new build with the same ProductCode.
        return "/i " + Quote(target) + " /qn /norestart" + (update ? " REINSTALL=ALL REINSTALLMODE=vamus" : "");
    }

    internal static int InstallStage(string actions) {
        if (actions.Contains("Rollback")) return 4;
        if (actions.Contains("InstallFinalize")) return 3;
        if (actions.Contains("InstallFiles")) return 2;
        return actions.Contains("CostInitialize") ? 1 : 0;
    }

    static int ReadStage(string log, ref long length) {
        try {
            if (!File.Exists(log)) return 0;
            using (var input = new FileStream(log, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
                if (input.Length == length || input.Length > 1024*1024) return 0;
                length = input.Length;
                using (var reader = new StreamReader(input))
                    return InstallStage(reader.ReadToEnd().Replace("\0",""));
            }
        } catch (IOException) { return 0; }
        catch (UnauthorizedAccessException) { return 0; }
    }

    static int RunMsiExec(string msiExe, string arguments, string folder, Action<string> report) {
        // Only action starts, in the private extraction folder. Exit and digest checks decide success.
        string log = Path.Combine(folder, "actions.log");
        string[] labels = {"", "正在准备安装文件…", "正在安装工作台文件…", "正在完成 Windows 安装…", "正在撤销未完成的安装…"};
        var info = new ProcessStartInfo(msiExe, arguments + " /la! " + Quote(log)) { UseShellExecute = false };
        using (var p = Process.Start(info)) {
            int shown = 0;
            long length = 0;
            while (!p.WaitForExit(450)) {
                int stage = ReadStage(log, ref length);
                if (stage > shown) report(labels[shown = stage]);
            }
            return p.ExitCode;
        }
    }

    internal static bool MatchesInstalledBinary(Stream file, string expected) {
        using (var hash = new SHA256Cng()) {
            var actual = BitConverter.ToString(hash.ComputeHash(file)).Replace("-", "");
            return String.Equals(actual, expected, StringComparison.OrdinalIgnoreCase);
        }
    }

    static void VerifyDesktop(string path) {
        var attribute = (AssemblyConfigurationAttribute)Attribute.GetCustomAttribute(
            typeof(Setup).Assembly, typeof(AssemblyConfigurationAttribute));
        if (attribute == null || !File.Exists(path)) throw new IOException("没有找到已安装的 SCIAuto 程序。");
        using (var input = File.OpenRead(path)) {
            if (!MatchesInstalledBinary(input, attribute.Configuration))
                throw new IOException("桌面程序未更新。请退出 SCIAuto 后重试。");
        }
    }

    internal static Action VerifyBeforeCommit(string installedExe, Action afterRegistration) {
        if (afterRegistration==null) return null;
        return () => {
            VerifyDesktop(installedExe);
            afterRegistration();
        };
    }

    internal static bool PayloadMatches(string root, IEnumerable<string> index, bool keepEnvironment=false) {
        bool desktop = false;
        foreach (string row in index) {
            if (row.Length <= 66 || row.Substring(64,2) != "  ") return false;
            string name = row.Substring(66);
            if (Path.IsPathRooted(name) || name.Split('/','\\').Contains("..")) return false;
            string path = Path.Combine(root, name);
            if (!File.Exists(path)) return false;
            if (keepEnvironment && name=="desktop.env") {
                UserInstall.SafePath(root,name);
                continue;
            }
            using (var input = File.OpenRead(path)) {
                if (!MatchesInstalledBinary(input,row.Substring(0,64))) return false;
            }
            desktop |= name == "SCIAuto.exe";
        }
        return desktop;
    }

    internal static bool MsiInstalled() {
        return InstalledForUser(ReadEmbeddedProductCode(), MsiQueryProductState);
    }

    internal static bool UseMsi(bool user, bool requested, bool msi) {
        if (user && (requested || msi))
            throw new IOException("当前用户安装与 MSI 安装不能混用。请先检查已安装的版本。");
        return msi || requested;
    }

    internal static bool CanSkipQuiet(bool registered, bool same, bool links) {
        return registered && same && links;
    }

    static bool CanResume() {
        try {
            bool user = !MsiInstalled();
            if (user && !UserInstall.Healthy()) return false;
            return PayloadMatches(InstallDirectory, PortablePayload.Index("SCIAuto.installed.sha256"),user);
        } catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
    }

    static int ResumeSetup(string[] args, Action<string> report) {
        if (!CanResume()) throw new IOException("应用文件已变化，请重试安装。");
        return Configure(Path.Combine(InstallDirectory,"SCIAuto.exe"), args, false, report);
    }

    static int Configure(string installedExe, IEnumerable<string> args, bool quiet, Action<string> report) {
        report("正在打开工作台设置…");
        var info = new ProcessStartInfo(installedExe, WizardArguments(args)) {UseShellExecute=false};
        using (var wizard = Process.Start(info)) {
            report(Configuring);
            wizard.WaitForExit();
            if (quiet) return wizard.ExitCode;
            if (wizard.ExitCode != 0) report(ConfigurationPending);
        }
        return 0;
    }

    static bool ExtractionFlag(string arg) {
        return arg.Equals("--extract-quick",StringComparison.OrdinalIgnoreCase) ||
            arg.Equals("--extract-msi",StringComparison.OrdinalIgnoreCase);
    }

    internal static bool ValidExtraction(string[] args) {
        if (!args.Any(ExtractionFlag)) return true;
        return args.Length == 2 && (args[0] == "--extract-quick" || args[0] == "--extract-msi")
            && !String.IsNullOrWhiteSpace(args[1]) && !args[1].TrimStart().StartsWith("--");
    }

    const string KeepEnvironment = "--keep-desktop-env";
    const string KeepApproval = "--keep-desktop-env-approval=";
    const string ExportApproval = "--export-desktop-env-approval=";

    static string ApprovalPath(string root, string path) {
        if (path.Length<4 || path[1]!=':' || path[2]!='\\' || path.IndexOf(':',2)>=0 ||
            !String.Equals(path,Path.GetFullPath(path),StringComparison.OrdinalIgnoreCase) ||
            path.StartsWith(Path.GetFullPath(root).TrimEnd('\\')+"\\",StringComparison.OrdinalIgnoreCase) ||
            path.Contains("~") || new DriveInfo(Path.GetPathRoot(path)).DriveType!=DriveType.Fixed)
            throw new ArgumentException("请指定安装目录以外的本地审批文件绝对路径。");
        return UserInstall.SafePath(Path.GetPathRoot(path),path.Substring(3));
    }

    // Bind a receipt to a specific installation and Windows user. Protect only the
    // fingerprint, never a copy of the private Compose settings.
    static byte[] ApprovalScope(string root) {
        return Encoding.UTF8.GetBytes("SCIAuto desktop.env approval v1\n"+WindowsIdentity.GetCurrent().User.Value+
            "\n"+Path.GetFullPath(root).TrimEnd('\\').ToUpperInvariant());
    }

    internal static void ExportEnvironmentApproval(string[] args, string root, Func<string,bool> confirm) {
        if (args.Length!=1 || !args[0].StartsWith(ExportApproval,StringComparison.Ordinal))
            throw new ArgumentException("请单独运行审批导出命令并确认已有配置。");
        string output=ApprovalPath(root,args[0].Substring(ExportApproval.Length));
        if (File.Exists(output) || Directory.Exists(output))
            throw new IOException("审批文件已存在，请使用新文件名。");
        if (!LoopbackProbe.SafeFile(Path.Combine(root,"desktop.env")))
            throw new IOException("未找到可安全沿用的 desktop.env。");
        using (var held=UserInstall.HoldEnvironment(root,null,confirm))
        using (var hash=SHA256.Create()) {
            if (held==null) throw new IOException("未找到 desktop.env。");
            byte[] token=ProtectedData.Protect(hash.ComputeHash(held),ApprovalScope(root),DataProtectionScope.CurrentUser);
            using (var file=new FileStream(output,FileMode.CreateNew,FileAccess.Write,FileShare.None))
            using (var writer=new BinaryWriter(file)) {
                writer.Write(token.Length);
                writer.Write(token);
            }
        }
    }

    static string ReadEnvironmentApproval(string root, string receipt) {
        string path=ApprovalPath(root,receipt);
        const string error="审批文件无效，请在当前 Windows 用户下重新批准沿用配置。";
        if (!LoopbackProbe.SafeFile(path)) throw new IOException(error);
        using (var reader=new BinaryReader(File.OpenRead(path))) {
            if (reader.BaseStream.Length<5 || reader.BaseStream.Length>4096) throw new IOException(error);
            int size=reader.ReadInt32();
            if (size!=reader.BaseStream.Length-4) throw new IOException(error);
            try {
                byte[] digest=ProtectedData.Unprotect(reader.ReadBytes(size),ApprovalScope(root),DataProtectionScope.CurrentUser);
                if (digest.Length!=32) throw new IOException(error);
                return BitConverter.ToString(digest).Replace("-","");
            } catch (CryptographicException) { throw new IOException(error); }
        }
    }

    internal static string EnvironmentApproval(string[] args, string root=null) {
        string option=args.FirstOrDefault(a=>a.StartsWith(KeepEnvironment,StringComparison.OrdinalIgnoreCase));
        if (option==null) return null;
        if (args.Length!=2 || !args.Contains("--quiet"))
            throw new ArgumentException("仅在静默重装时可单独指定审批文件。");
        if (option.StartsWith(KeepApproval,StringComparison.Ordinal))
            return ReadEnvironmentApproval(root ?? InstallDirectory,option.Substring(KeepApproval.Length));
        if (!option.StartsWith(KeepEnvironment+"=",StringComparison.Ordinal) ||
            option.Length!=KeepEnvironment.Length+65 || !option.Skip(KeepEnvironment.Length+1).All(Uri.IsHexDigit))
            throw new ArgumentException("静默沿用现有配置请使用 --quiet --keep-desktop-env-approval=<审批文件绝对路径>。");
        return option.Substring(KeepEnvironment.Length+1);
    }

    static int ExportApprovalOnly(string[] args) {
        try {
            return Locked(()=>{
                ExportEnvironmentApproval(args,InstallDirectory,path=>MessageBox.Show(
                    "是否批准今后静默重装时沿用这份 Docker 配置？仅在确认来源可信时批准。\n\n"+path+
                    "\n\n审批文件将保存到\n"+args[0].Substring(ExportApproval.Length)+
                    "\n\n本次不安装软件。配置变化后需重新批准。","批准沿用 desktop.env",
                    MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)==DialogResult.Yes);
                return 0;
            });
        } catch (Exception error) {
            Console.Error.WriteLine(error.Message);
            return 1;
        }
    }

    static bool ConfirmEnvironment(string path) {
        return MessageBox.Show("检测到已有的 Docker 配置。仅在确认文件来源可信时沿用。\n\n"+path+
            "\n\n是否保留此文件并继续安装？","确认沿用 desktop.env",MessageBoxButtons.YesNo,
            MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)==DialogResult.Yes;
    }

    internal static bool OpenAfterInstall(bool quiet, IEnumerable<string> forwarded) {
        return !quiet && !forwarded.Any();
    }

    static void LaunchDesktop(string app, Action<string> report, string onFailure) {
        report("正在打开工作台…");
        try {
            using (var launcher = Process.Start(new ProcessStartInfo(app) {
                WorkingDirectory = Path.GetDirectoryName(app), UseShellExecute = true
            })) {
                if (launcher == null) report(onFailure);
            }
        } catch (Win32Exception) { report(onFailure); }
        catch (IOException) { report(onFailure); }
        catch (UnauthorizedAccessException) { report(onFailure); }
    }

    static int Locked(Func<int> action) {
        string sid = WindowsIdentity.GetCurrent().User.Value;
        using (var gate = new Mutex(false, @"Local\SCIAuto-Setup-" + sid)) {
            try {
                if (!gate.WaitOne(0)) return 1618;
            } catch (AbandonedMutexException) { }
            try { return action(); }
            finally { gate.ReleaseMutex(); }
        }
    }

    static int Maintain(string desktopName, bool toolsOnly) {
        try {
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            return Locked(() => {
                string previous;
                if (LegacyMigration.Find(ReadEmbeddedProductCode(),MsiInstalled(),out previous)!=null)
                    throw new IOException("请通过 Windows Installer 管理已安装的 MSI 版本。");
                return UserInstall.Uninstall(() => {
                    try { CheckDesktopIdle(desktopName); }
                    catch (IOException ex) {
                        throw new IOException("无法确认工作台已停止。请保存工作、核对运行任务，从托盘停止服务并退出安装版和便携版后重试。", ex);
                    }
                }, toolsOnly);
            });
        } catch (Exception ex) {
            MessageBox.Show(ex.Message, toolsOnly ? "迁移与空间" : "卸载未完成", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 1;
        }
    }

    internal static bool RepairComplete(InstallRepair plan) {
        return !plan.EnvironmentMissing && !plan.CanRepair && plan.Changed.Length==0 &&
            !plan.Preserved.Any(name=>name!="desktop.env") && CanResume() && UserRegistration.ShortcutsMatch();
    }

    static void ReviewRepair(InstallWindow owner,string desktopName) {
        InstallRepair plan=null;
        try {
            plan=MaintenanceCenter.Wait("正在核对同版安装记录和应用文件…",InstallRepair.Inspect);
            bool links=UserRegistration.ShortcutsMatch();
            bool allow=plan.CanRepair || (!links && CanResume() && UserRegistration.SafeToMigrate());
            if (!RepairDialog.Show(owner,"核对本机安装",RepairDialog.Details(plan,links),allow)) return;
            int result=MaintenanceCenter.Wait("正在复核安装记录并补回缺失项…",()=>
                Locked(()=>Deploy(new[]{"--repair"},false,true,desktopName,delegate {},null,null,plan,links)));
            if (result==1618) throw new IOException("安装或维护正在运行，请稍后重新检查。");
            if (result!=0) throw new IOException("修复未完成。请保留已有文件并核对安装包。");
            var after=MaintenanceCenter.Wait("正在重新核对应用…",InstallRepair.Inspect);
            bool complete=RepairComplete(after);
            RepairDialog.Show(owner,complete ? "修复完成" : "仍有项目需要核对",
                RepairDialog.Details(after,UserRegistration.ShortcutsMatch())+"\n"+plan.CleanupNotice);
            if (complete) owner.Repaired();
        } catch (Exception error) {
            RepairDialog.Show(owner,"安装修复未完成",error.Message+"\n请保存工作并退出应用，用最初安装的同一份安装包重新检查。\n"+
                (plan==null ? "" : plan.CleanupNotice));
        }
    }

    [STAThread] static int Main(string[] args) {
        if (args.Any(a=>a.StartsWith(UpdateHandoff.Flag,StringComparison.OrdinalIgnoreCase)))
            return AcceptDesktopUpdate(args);
        if (!ValidExtraction(args) || !LegacyMigration.ValidRequest(args)) return 1;
        if (args.Contains("--uninstall") || args.Contains("--maintenance"))
            return args.Length == 1 ? Maintain(GetCurrentDesktopName(),args[0]=="--maintenance") : 1;
        if (typeof(Setup).Assembly.GetManifestResourceInfo("SCIAuto.maintenance") == null) return 1;
        if (args.Any(a=>a.StartsWith("--export-desktop-env",StringComparison.OrdinalIgnoreCase)))
            return ExportApprovalOnly(args);
        if (args.Any(a=>a.StartsWith(KeepEnvironment,StringComparison.OrdinalIgnoreCase)) && !args.Contains("--quiet"))
            return 1;
        if (args.Length > 0 && args[0] == "--extract-quick") {
            try { return Run(args, true, true, null, delegate { }, args[1]); }
            catch (Exception ex) { Console.Error.WriteLine(ex.Message); return 1; }
        }
        bool extract = args.Length > 0 && args[0] == "--extract-msi";
        bool quiet = args.Any(a => a == "--quiet");
        // Identify the launch desktop before dispatching any work to the thread pool.
        string desktopName = extract ? null : GetCurrentDesktopName();
        if (extract || quiet) {
            try { return Run(args, extract, quiet, desktopName, delegate { }); }
            catch (Exception ex) { Console.Error.WriteLine(ex.Message); return 1; }
        }
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        string previous=null, source=null, blocked=null;
        try { source=LegacyMigration.Find(ReadEmbeddedProductCode(),MsiInstalled(),out previous); }
        catch (IOException error) { blocked=error.Message; }
        bool eligible = args.Length==0 && LegacyMigration.Eligible(source);
        bool retryMigration = eligible && UserRegistration.Pending(source);
        bool dual = source!=null && UserRegistration.Registered && !retryMigration;
        bool offerMigration = LegacyMigration.CanOffer(args,eligible,dual);
        var primary = offerMigration ? new[]{"--migrate"} : args;
        using (var window = new InstallWindow(report => Run(primary, false, false, desktopName, report, null, offerMigration ? source : null))) {
            if (blocked!=null) window.BlockMigration(blocked);
            else if (source!=null && args.Contains("--repair")) window.BlockMigration("MSI 安装请通过 Windows Installer 修复。");
            else if (dual) window.BlockMigration("发现两份安装记录。若迁移中断，请使用上次的安装包。");
            else if (previous!=null && !offerMigration) window.BlockMigration("旧版 MSI 需要单独迁移。请直接打开安装包并确认迁移。");
            else if (retryMigration) window.OfferMigration(null);
            else if (previous!=null) window.OfferMigration(null,previous);
            else if (offerMigration) window.OfferMigration(report => Run(args,false,false,desktopName,report));
            else if (source==null && InstallRepair.SameRelease()) {
                if (CanResume() && !args.Contains("--repair")) window.OfferResume(report => ResumeSetup(args,report));
                window.OfferRepair(()=>ReviewRepair(window,desktopName));
            }
            else if (source==null && args.Contains("--repair")) window.BlockMigration("没有匹配的同版安装记录。");
            else if (CanResume()) window.OfferResume(report => ResumeSetup(args, report));
            else if (MsiInstalled() || UserRegistration.Registered) window.OfferUpgrade();
            else if (args.Length == 0 && !Directory.Exists(InstallDirectory)) {
                string destination = Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "SCIAuto");
                if (PortablePayload.Allowed(destination))
                    window.OfferQuick(report => Run(args, false, false, desktopName, report, destination));
            }
            Application.Run(window);
            return window.Result;
        }
    }

    internal static void CopyPayload(Stream source, Stream file, long size, byte[] expected, Action<string> report) {
        const string stage = "正在解包并校验安装文件… ";
        var buffer = new byte[1024 * 1024];
        using (var hash = new SHA256Cng()) {
            int last = 0;
            long left = size;
            while (left > 0) {
                int n = source.Read(buffer, 0, (int)Math.Min(buffer.Length, left));
                if (n == 0) throw new EndOfStreamException();
                file.Write(buffer, 0, n);
                hash.TransformBlock(buffer, 0, n, buffer, 0);
                left -= n;
                int percent = (int)((size - left) * 100 / size);
                if (percent < 100 && percent >= last + 10) {
                    report(stage + percent + "%");
                    last = percent;
                }
            }
            hash.TransformFinalBlock(buffer, 0, 0);
            if (!hash.Hash.SequenceEqual(expected)) throw new InvalidDataException("安装文件摘要不符。");
        }
        report(stage + "100%");
    }

    static int Run(string[] args, bool extract, bool quiet, string desktopName, Action<string> report, string portableFolder = null, string expectedSource=null) {
        if (extract || portableFolder != null) return Deploy(args,extract,quiet,desktopName,report,portableFolder);
        return Locked(() => Deploy(args,false,quiet,desktopName,report,null,expectedSource));
    }

    static int Deploy(string[] args, bool extract, bool quiet, string desktopName, Action<string> report,
                      string portableFolder, string expectedSource=null, InstallRepair reviewed=null, bool reviewedLinks=false,
                      string priorCommit=null, Action afterRegistration=null) {
        if (afterRegistration!=null && priorCommit==null)
            throw new InvalidOperationException("仅允许已确认的更新在安装提交前验证。");
        string expectedEnv=EnvironmentApproval(args);
        var forwardArgs = args.Where(a => a != "--extract-msi" && a != "--msi" && a != "--repair" && a!="--migrate"
            && !a.StartsWith(KeepEnvironment+"=",StringComparison.Ordinal)
            && !a.StartsWith(KeepApproval,StringComparison.Ordinal)).ToList();
        bool standard = !extract && portableFolder == null;
        string previous=null;
        string source=standard ? LegacyMigration.Find(ReadEmbeddedProductCode(),MsiInstalled(),out previous) : null;
        bool update = source!=null;
        if (expectedSource!=null && source!=expectedSource)
            throw new LegacyMigration.SourceChanged();
        if (previous!=null && !args.Contains("--migrate"))
            throw new IOException("检测到不同产品代码的旧版 MSI。请打开安装包选择迁移并更新。");
        bool user = standard && UserRegistration.Registered;
        if (update && UserRegistration.Pending(source)) {
            if (!args.Contains("--migrate"))
                throw new IOException("上次迁移被中断。请用同一安装包选择“继续迁移”。");
            user=false;
        }
        bool migrate = args.Contains("--migrate") && !user;
        if (migrate && (!update || !LegacyMigration.Eligible(source)))
            throw new IOException("找不到可安全迁移的当前用户 MSI 安装。");
        bool msi = standard && UseMsi(user,args.Contains("--msi"),update) && !migrate;
        bool fresh = standard && !user && !msi && !migrate;
        if (priorCommit!=null && (!user || update || msi || migrate || InstallRepair.SameRelease()))
            throw new IOException("已安装版本或安装方式已变化，未更新。");
        bool repair=args.Contains("--repair");
        if (repair && (!user || update || msi || migrate || !InstallRepair.SameRelease()))
            throw new IOException("没有匹配的同版安装记录。请使用最初安装的同一份安装包。");
        if (reviewed!=null && (!user || update || msi || migrate))
            throw new IOException("安装登记已变化，请重新检查。");
        if (expectedEnv!=null && !fresh) throw new IOException("仅在重新安装时可确认已有的 desktop.env。");
        bool configure = !quiet || forwardArgs.Any(a => a.StartsWith("--mode=", StringComparison.OrdinalIgnoreCase) ||
                a == "--configure" || a == "--setup");
        string installedExe = Path.Combine(InstallDirectory, "SCIAuto.exe");
        if (priorCommit==null && quiet && standard && !migrate && !args.Contains("--repair") && (update || user) &&
            CanSkipQuiet(update || user, CanResume(), UserRegistration.ShortcutsMatch())) {
            if (!configure) return 0;
            CheckDesktopIdle(desktopName);
            return Configure(installedExe,forwardArgs,true,report);
        }
        string tempDir = null, staging = null;
        FileStream retained=null;
        try {
            if (extract && args.Length != 2) {
                throw new ArgumentException("Usage: --extract-msi <output.msi>");
            }
            string target;
            if (extract && portableFolder == null) {
                target = Path.GetFullPath(args[1]);
            } else {
                tempDir = Path.Combine(Path.GetTempPath(), "SCIAuto-" + Guid.NewGuid().ToString("N"));
                Directory.CreateDirectory(tempDir);
                target = Path.Combine(tempDir, "SCIAuto.msi");
            }
            staging = target + "." + Guid.NewGuid().ToString("N") + ".part";
            using (var stream = File.OpenRead(Application.ExecutablePath)) {
                var trailer = new BinaryReader(stream);
                stream.Position = 0x3c;
                int pe = trailer.ReadInt32();
                stream.Position = pe;
                if (trailer.ReadUInt32() != 0x4550) throw new InvalidDataException("无效的 PE 文件。");
                stream.Position = pe + 6;
                int sections = trailer.ReadUInt16();
                stream.Position = pe + 20;
                int optional = trailer.ReadUInt16();
                long end = 0;
                long table = pe + 24 + optional;
                for (int i = 0; i < sections; i++) {
                    stream.Position = table + 40 * i + 16;
                    long bytes = trailer.ReadUInt32();
                    long offset = trailer.ReadUInt32();
                    end = Math.Max(end, offset + bytes);
                }
                stream.Position = end;
                if (Encoding.ASCII.GetString(trailer.ReadBytes(8)) != "SCIAUTO1") {
                    throw new InvalidDataException("安装包不完整。");
                }
                long size = trailer.ReadInt64();
                byte[] expected = trailer.ReadBytes(32);
                if (size <= 0 || size > stream.Length - 48) throw new InvalidDataException("无效的安装包长度。");
                if (stream.Length - stream.Position < size) throw new EndOfStreamException();
                using (var file = new FileStream(staging, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    CopyPayload(stream, file, size, expected, report);
            }
            File.Move(staging, target);
            staging = null;
            if (portableFolder != null) {
                string app = PortablePayload.Extract(target, portableFolder, report);
                if (!extract) LaunchDesktop(app, report, PortableReady);
                return 0;
            }
            if (extract) return 0;

            if (fresh) retained=UserInstall.HoldEnvironment(InstallDirectory,expectedEnv,
                quiet ? null : new Func<string,bool>(ConfirmEnvironment));
            report("正在检查已运行的 SCIAuto…");
            CheckDesktopIdle(desktopName);
            if (priorCommit!=null && priorCommit!=UpdateIdentity.Check(InstallDirectory,DesktopStateDirectory))
                throw new IOException("原安装已更改，未更新。");
            if (repair || (priorCommit==null && user && InstallRepair.SameRelease())) {
                var plan=reviewed ?? InstallRepair.Inspect();
                Action idle=()=>CheckDesktopIdle(desktopName);
                string standardState=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "SCIAuto","state");
                var guard=UninstallPlan.ForMaintenance(InstallDirectory,DesktopStateDirectory,
                    String.Equals(DesktopStateDirectory,standardState,StringComparison.OrdinalIgnoreCase));
                try {
                    guard.RunWhileIdle(idle,()=>{
                        if (reviewed!=null && reviewedLinks!=UserRegistration.ShortcutsMatch())
                            throw new IOException("快捷方式已变化，请重新检查。");
                        if (plan.CanRepair) plan.Apply(target,report,idle);
                        if (!reviewedLinks && CanResume() && !UserRegistration.ShortcutsMatch()) UserRegistration.RestoreShortcuts();
                        return "";
                    });
                } finally {
                    if (reviewed==null && !String.IsNullOrEmpty(plan.CleanupNotice)) Console.Error.WriteLine(plan.CleanupNotice);
                }
                if (reviewed!=null) return 0; // The review window always performs a fresh inspection.
                if (!RepairComplete(InstallRepair.Inspect()))
                    throw new IOException("已保留不匹配的现有文件，请打开同版安装包核对。");
                return configure ? Configure(installedExe,forwardArgs,quiet,report) : 0;
            }
            if (msi) {
                string msiExe = Path.Combine(Environment.SystemDirectory, "msiexec.exe");
                report(update ? "正在等待 Windows 校验并更新 SCIAuto…" : "正在等待 Windows 校验并安装 SCIAuto…");
                int exitCode = RunMsiExec(msiExe, InstallArguments(target, update), tempDir, report);
                if (exitCode != 0) return exitCode;
            } else {
                Action<string> review=null;
                if (priorCommit!=null) review=stage=>{
                    CheckStagedUpgrade(stage);
                    CheckDesktopIdle(desktopName);
                    if (priorCommit!=UpdateIdentity.Check(InstallDirectory,DesktopStateDirectory))
                        throw new IOException("原安装已变化，保留现有文件。");
                };
                UserInstall.Install(target,report,migrate ? source : null,retained,review,
                    VerifyBeforeCommit(installedExe,afterRegistration));
            }
            if (afterRegistration==null) {
                report("正在核对已安装的桌面程序…");
                VerifyDesktop(installedExe);
            }
            // A normal launch owns first-run setup, honors "save only", then opens the
            // workbench. Explicit configuration and unattended deployments keep their CLI.
            if (OpenAfterInstall(quiet,forwardArgs)) {
                LaunchDesktop(installedExe,report,ConfigurationPending);
                return 0;
            }
            return configure ? Configure(installedExe, forwardArgs, quiet, report) : 0;
        } finally {
            if (retained!=null) retained.Dispose();
            if (staging != null && File.Exists(staging)) File.Delete(staging);
            if (tempDir != null) {
                string tempFile = Path.Combine(tempDir, "SCIAuto.msi");
                if (File.Exists(tempFile)) File.Delete(tempFile);
                if (Directory.Exists(tempDir)) Directory.Delete(tempDir, true);
            }
        }
    }
}
