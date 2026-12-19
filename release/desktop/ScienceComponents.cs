using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static partial class Desktop {
    // The bridge can only open the dialog. No message fields are used as commands or paths.
    sealed class ScienceInfo {
        public bool ok { get; set; }
        public bool installed { get; set; }
        public bool selected { get; set; }
        public bool active { get; set; }
        public bool overridden { get; set; }
        public bool notebook { get; set; }
        public int packages { get; set; }
        public string action { get; set; }
        public string status { get; set; }
        public string sha256 { get; set; }
        public string activeSha256 { get; set; }
        public string candidateSha256 { get; set; }
        public string activeName { get; set; }
        public string candidateName { get; set; }
        public string trustSource { get; set; }
        public string message { get; set; }

        internal string Summary {
            get { return packages + " 个包" + (notebook ? "，含 Notebook" : "，不含 Notebook"); }
        }

        internal string Verification {
            get { return trustSource == "builtin" ? "内置可信清单" : "独立校验文件"; }
        }

        internal string CandidateLabel {
            get { return String.IsNullOrWhiteSpace(candidateName) ? (selected ? "已选用" : "待选用") : candidateName; }
        }
    }

    static bool ValidScienceHash(string value) {
        return value != null && Regex.IsMatch(value, @"\A[0-9a-fA-F]{64}\z");
    }

    static string ScienceLocalPath(string path, bool directory) {
        const string local = "请选择本机已有的普通目录或文件，不支持网络路径和目录链接。";
        if (path == null || !Regex.IsMatch(path, @"\A[A-Za-z]:\\") || path.IndexOf(':', 2) >= 0)
            throw new IOException(local);
        string full = Path.GetFullPath(path);
        var drive = new DriveInfo(Path.GetPathRoot(full));
        if (drive.DriveType != DriveType.Fixed && drive.DriveType != DriveType.Removable) throw new IOException(local);
        string part = drive.RootDirectory.FullName;
        foreach (var name in full.Substring(part.Length).Split(new[] {'\\'}, StringSplitOptions.RemoveEmptyEntries)) {
            part = Path.Combine(part, name);
            if ((File.GetAttributes(part) & FileAttributes.ReparsePoint) != 0) throw new IOException(local);
        }
        if (directory ? !Directory.Exists(full) : !File.Exists(full)) throw new IOException(local);
        return full;
    }

    static string SciencePython() {
        var profile = ReadJson(Path.Combine(stateDir, "setup-profile.json"));
        if (SavedMode(profile) != "local-python")
            throw new IOException("本机科研组件仅用于本机 Python 模式。Docker 模式请使用科学计算镜像。");
        string python = profile.ContainsKey("basePython") ? Convert.ToString(profile["basePython"]) : "";
        if (String.IsNullOrWhiteSpace(python)) python = ManagedPython.Executable(stateDir);
        if (!String.Equals(Path.GetFileName(python), "python.exe", StringComparison.OrdinalIgnoreCase))
            throw new IOException("未找到已配置的 Python。请先在工作台设置中配置本机解释器。");
        return ScienceLocalPath(python, false);
    }

    static string IndependentProof(string folder, string path) {
        string file = ScienceLocalPath(path, false);
        if (file.StartsWith(folder.TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase))
            throw new IOException("请从组件目录外选择通过独立可信渠道获取的校验文件。");
        return file;
    }

    static ScienceInfo RunScience(string action, string folder, ScienceInfo expected, IProgress<string> progress,
                                  string verificationFile = null) {
        string python = SciencePython();
        string script = ScienceLocalPath(Path.Combine(root, "science_bundle.py"), false);
        VerifyHelper(ReadJson(Path.Combine(root, "components.json")), script, "scienceBundleSHA256");
        var args = new List<string> { "-IB", "-X", "utf8", script, "desktop", action, "--state", ScienceLocalPath(stateDir, true) };
        bool bundle = action == "verify" || action == "import";
        bool pinned = action == "import" || action == "check" || action == "activate";
        string source = verificationFile == null ? "builtin" : "file";
        if (bundle) {
            folder = ScienceLocalPath(folder, true);
            args.AddRange(new[] { "--bundle", folder });
            if (verificationFile != null)
                args.AddRange(new[] { "--verification-file", IndependentProof(folder, verificationFile) });
        }
        string hash = expected == null ? null : bundle ? expected.sha256 : expected.candidateSha256;
        if (pinned) {
            if (!ValidScienceHash(hash) || (bundle && source != expected.trustSource))
                throw new IOException("先前的校验已失效，请重新校验组件包。");
            args.AddRange(new[] { bundle ? "--expected-sha256" : "--sha256", hash });
        } else if (action != "verify" && action != "status" && action != "reset")
            throw new ArgumentException("未知组件操作。");
        if (action == "import") args.Add("--trusted-wheels");
        var info = new ProcessStartInfo(python, String.Join(" ", args.Select(Quote))) {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        info.EnvironmentVariables.Clear();
        foreach (string key in new[] { "SYSTEMROOT", "WINDIR", "COMSPEC", "SYSTEMDRIVE", "PATHEXT", "TEMP", "TMP", "SCIAUTO_PYTHON" }) {
            string value = Environment.GetEnvironmentVariable(key);
            if (value != null) info.EnvironmentVariables[key] = value;
        }
        using (var proc = new Process { StartInfo = info }) {
            proc.ErrorDataReceived += (s, e) => {
                if (e.Data != null && e.Data.StartsWith("PROGRESS ", StringComparison.Ordinal))
                    progress.Report(e.Data.Substring(9));
            };
            proc.Start();
            proc.BeginErrorReadLine();
            var stdout = proc.StandardOutput.ReadToEndAsync();
            if (!proc.WaitForExit(1800000)) {
                try { proc.Kill(); } catch (InvalidOperationException) { }
                throw new IOException("组件操作超时，请刷新检查环境状态。");
            }
            proc.WaitForExit();
            string line = stdout.GetAwaiter().GetResult().Split(new[] {'\r','\n'}, StringSplitOptions.RemoveEmptyEntries).LastOrDefault();
            if (String.IsNullOrEmpty(line)) throw new IOException("组件助手没有返回结果，请检查本机解释器和安装包。");
            var result = new JavaScriptSerializer().Deserialize<ScienceInfo>(line);
            if (result == null || result.action != action) throw new IOException("组件助手返回了无法核对的操作结果。");
            if (!result.ok || proc.ExitCode != 0) throw new IOException(String.IsNullOrWhiteSpace(result.message)
                ? "操作未完成，请刷新并复核组件。" : result.message);
            if ((bundle && (!ValidScienceHash(result.sha256) || result.trustSource != source || result.packages < 1)) ||
                (pinned && (hash != result.sha256 || result.packages < 1)))
                throw new IOException("组件回执与所选清单不一致，请刷新并重试。");
            if ((pinned && !bundle && result.candidateSha256 != hash) ||
                (action == "import" && (!result.installed || result.candidateSha256 != hash)) ||
                (action == "activate" && (!result.selected || result.activeSha256 != hash)) ||
                (action == "reset" && (result.active || result.selected || !String.IsNullOrEmpty(result.activeSha256))))
                throw new IOException("未确认环境变更，请刷新并复核。");
            return result;
        }
    }

    sealed class ScienceDialog : Form {
        readonly Func<string> choose, chooseProof;
        readonly Func<string, bool> consent;
        readonly TextBox folder, proof;
        string verificationFile;
        readonly Label feedback, selection, contents;
        readonly Button verify, import, check, activate, reset, pick, pickProof, builtin, refresh, finish;
        readonly ToolTip hints = new ToolTip();
        readonly Color normal = Color.FromArgb(250, 250, 250);
        readonly Color muted = Color.FromArgb(181, 181, 181);
        ScienceInfo candidate, verified;
        bool busy;
        int operation;
        internal SetupResult Result { get; private set; }

        internal ScienceDialog(Func<string> picker = null, Func<string,bool> confirm = null,
                               float dpi = 0, Size? available = null, Func<string> proofPicker = null) {
            choose = picker ?? PickDirectory;
            chooseProof = proofPicker ?? PickProof;
            consent = confirm ?? Confirm;
            Result = SetupResult.Cancelled;
            Text = "SCIAuto · 科研组件";
            Icon = LoadAppIcon();
            StartPosition = FormStartPosition.CenterParent;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = MinimizeBox = false;
            BackColor = Color.FromArgb(23, 23, 23);
            ForeColor = normal;
            AutoScaleMode = AutoScaleMode.None;
            AutoScroll = true;
            ClientSize = new Size(638, 504);
            HandleCreated += (s,e) => ApplyImmersiveTitleBar(Handle, true);
            Caption("title", "科研组件", 18, 32, normal);
            Caption("hint", "离线导入独立环境。切换仅影响新任务，已有内核不变。", 53, 24, muted);
            Caption("pathLabel", "包含 science-lock.json 的组件包目录", 91, 23, normal);
            folder = Field("bundle", 119, 450);
            folder.ReadOnly = true;
            pick = ActionButton("pick", "选择目录…", 486, 116, 126);
            Caption("proofLabel", "自定义组件包请使用从独立可信渠道获取的校验文件", 162, 23, normal);
            proof = Field("proof", 190, 323);
            proof.ReadOnly = true;
            proof.Text = "自动匹配内置可信清单";
            pickProof = ActionButton("pickProof", "选择校验文件…", 359, 187, 141);
            builtin = ActionButton("builtin", "使用内置", 510, 187, 102);
            verify = ActionButton("verify", "校验组件包", 26, 229, 120);
            import = ActionButton("import", "导入新环境…", 156, 229, 131, true);
            Controls.Add(new Panel { Bounds = new Rectangle(26, 279, 586, 1), BackColor = Color.FromArgb(56,56,56) });
            selection = Caption("selection", "正在读取本机环境…", 292, 26, normal);
            selection.Width = 495;
            refresh = ActionButton("refresh", "刷新", 532, 291, 80);
            contents = Caption("contents", "", 321, 24, muted);
            check = ActionButton("check", "复核候选", 26, 358, 110);
            activate = ActionButton("activate", "选用候选…", 146, 358, 132);
            reset = ActionButton("reset", "切回原环境…", 288, 358, 132);
            feedback = Caption("feedback", "", 401, 78, muted);
            feedback.Width = 480;
            finish = ActionButton("finish", "关闭", 524, 443, 88);
            CancelButton = finish;
            pick.Click += async (s,e) => await Browse(false);
            pickProof.Click += async (s,e) => await Browse(true);
            builtin.Click += async (s,e) => await VerifySource(null);
            refresh.Click += async (s,e) => await Execute("status");
            verify.Click += async (s,e) => await Execute("verify");
            import.Click += async (s,e) => await Execute("import");
            check.Click += async (s,e) => await Execute("check");
            activate.Click += async (s,e) => await Execute("activate");
            reset.Click += async (s,e) => await Execute("reset");
            finish.Click += (s,e) => Close();
            FormClosing += (s,e) => {
                if (busy && e.CloseReason == CloseReason.UserClosing) {
                    e.Cancel = true;
                    Notice("正在处理组件，请等待操作结束后关闭。");
                }
            };
            Shown += async (s,e) => await Execute("status");
            if (dpi <= 0) using (var display = Graphics.FromHwnd(IntPtr.Zero)) dpi = display.DpiX;
            FitControls(dpi, available ?? Screen.FromPoint(Cursor.Position).WorkingArea.Size);
            UpdateButtons();
        }

        // The native point fonts can scale even when a fixed dialog's bounds do not.
        // Keep layout and text on the same scale, capped by the monitor work area.
        void FitControls(float dpi, Size room) {
            float fit = Math.Min((room.Width - 32) / 638f, (room.Height - 64) / 504f);
            float scale = Math.Max(1f, Math.Min(dpi / 96f, fit));
            Func<int, int> px = n => (int)Math.Round(n * scale);
            SuspendLayout();
            ClientSize = new Size(px(638), px(504));
            Font = new Font("Microsoft YaHei UI", px(13), FontStyle.Regular, GraphicsUnit.Pixel);
            foreach (Control item in Controls) {
                Rectangle bounds = item.Bounds;
                if (item.Name == "title")
                    item.Font = new Font(Font.FontFamily, px(21), FontStyle.Bold, GraphicsUnit.Pixel);
                else if (item is Button) item.Font = Font;
                item.Bounds = new Rectangle(px(bounds.X), px(bounds.Y), px(bounds.Width),
                    px(item is TextBox ? 27 : bounds.Height));
            }
            ResumeLayout(true);
        }

        Label Caption(string name, string text, int y, int height, Color color) {
            var label = new Label { Name = name, Text = text, UseMnemonic = false, AutoEllipsis = true,
                Bounds = new Rectangle(26, y, 586, height), ForeColor = color, TextAlign = ContentAlignment.MiddleLeft };
            Controls.Add(label);
            return label;
        }

        TextBox Field(string name, int y, int width) {
            var field = new TextBox { Name = name, AutoSize = false, Bounds = new Rectangle(26, y, width, 30),
                BackColor = Color.FromArgb(36,36,36), ForeColor = normal, BorderStyle = BorderStyle.FixedSingle };
            Controls.Add(field);
            return field;
        }

        Button ActionButton(string name, string text, int x, int y, int width, bool primary = false) {
            var button = CreateStudioFlatButton(text, new Point(x, y), new Size(width, 32), primary);
            button.Name = name;
            // The native disabled caption is nearly black on the dark studio background.
            button.Paint += (s, e) => {
                if (button.Enabled || SystemInformation.HighContrast) return;
                e.Graphics.Clear(Color.FromArgb(36, 36, 36));
                ControlPaint.DrawBorder(e.Graphics, button.ClientRectangle, Color.FromArgb(70,70,70), ButtonBorderStyle.Solid);
                TextRenderer.DrawText(e.Graphics, button.Text, button.Font, button.ClientRectangle, muted,
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
            };
            Controls.Add(button);
            return button;
        }

        protected override void OnLoad(EventArgs e) {
            base.OnLoad(e);
            Rectangle work = Screen.FromControl(this).WorkingArea;
            Size = new Size(Math.Min(Width, work.Width), Math.Min(Height, work.Height));
        }

        protected override void Dispose(bool disposing) {
            if (disposing) hints.Dispose();
            base.Dispose(disposing);
        }

        void Notice(string text, bool error = false) {
            feedback.ForeColor = error ? Color.FromArgb(252,165,165) : muted;
            feedback.Text = text;
            hints.SetToolTip(feedback, text);
        }

        void UpdateButtons() {
            bool ready = candidate != null && candidate.installed && ValidScienceHash(candidate.candidateSha256) &&
                (candidate.status == "active" || candidate.status == "ready" || candidate.status == "broken");
            pick.Enabled = refresh.Enabled = !busy;
            pickProof.Enabled = verify.Enabled = !busy && folder.Text.Length > 0;
            builtin.Enabled = verify.Enabled && verificationFile != null;
            import.Enabled = !busy && verified != null;
            check.Enabled = !busy && ready;
            activate.Enabled = check.Enabled && (!candidate.selected || candidate.status == "broken");
            reset.Enabled = !busy && candidate != null && (ValidScienceHash(candidate.activeSha256) || candidate.status == "broken");
            finish.Enabled = !busy;
        }

        string PickProof() {
            using (var dialog = new OpenFileDialog {
                Title = "选择独立可信渠道提供的校验文件", Filter = "组件校验文件|*.science-trust.json|JSON 文件|*.json",
                CheckFileExists = true, RestoreDirectory = true, DereferenceLinks = false
            }) return dialog.ShowDialog(this) == DialogResult.OK ? dialog.FileName : null;
        }

        Task VerifySource(string file) {
            verified = null;
            verificationFile = file;
            proof.Text = file == null ? "自动匹配内置可信清单" : Path.GetFileName(file);
            hints.SetToolTip(proof, file ?? proof.Text);
            return Execute("verify");
        }

        string PickDirectory() {
            using (var dialog = new FolderBrowserDialog { Description = "选择包含 science-lock.json 的本地目录", ShowNewFolderButton = false })
                return dialog.ShowDialog(this) == DialogResult.OK ? dialog.SelectedPath : null;
        }

        async Task Browse(bool selectingProof) {
            try {
                string chosen = selectingProof ? chooseProof() : choose();
                if (chosen == null) return;
                if (!selectingProof) {
                    folder.Text = ScienceLocalPath(chosen, true);
                    hints.SetToolTip(folder, folder.Text);
                }
                await VerifySource(selectingProof ? chosen : null);
            } catch (Exception ex) {
                verified = null;
                UpdateButtons();
                Notice(ex.Message, true);
            }
        }

        bool Confirm(string text) {
            return MessageBox.Show(this, text, "SCIAuto · 科研组件", MessageBoxButtons.YesNo,
                MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) == DialogResult.Yes;
        }

        bool Approved(string action) {
            if (action == "import") return verified != null && consent(
                "确认导入已验证的组件包？\n\n" + folder.Text + "\n" + verified.Summary + "\n已通过" +
                verified.Verification + "校验。\n\n导入会以当前用户权限运行组件代码。虚拟环境不能阻止文件访问。" +
                "将新建环境并复核，不覆盖原环境，也不自动选用。");
            if (action == "activate") return consent("复核后为新建本地任务选用此候选环境？\n\n" +
                candidate.CandidateLabel + "\n" + candidate.Summary + "\n\n已运行的内核不变。显式设置的 SCIAUTO_PYTHON 仍优先。");
            if (action == "reset") return consent("新建任务切回原有解释器？已导入的组件、已有内核和项目文件均保留。");
            return true;
        }

        void Display(ScienceInfo value) {
            candidate = value;
            string current = ValidScienceHash(value.activeSha256) ?
                (!String.IsNullOrWhiteSpace(value.activeName) ? value.activeName : value.selected ? "当前候选环境" : "上次选用的科研环境") :
                value.status == "broken" ? "状态异常" : "原有解释器";
            selection.Text = "当前选择    " + current + (value.overridden ? "   SCIAUTO_PYTHON 优先" :
                value.active ? "   已启用" : ValidScienceHash(value.activeSha256) ? "   暂不可用" : "");
            contents.Text = "候选环境    " + (value.installed && ValidScienceHash(value.candidateSha256) ?
                value.CandidateLabel + "   " + value.Summary :
                value.status == "broken" ? "无法验证，请重新导入或切回原环境。" : "尚未导入本机科研组件。");
            hints.SetToolTip(selection, selection.Text);
            hints.SetToolTip(contents, contents.Text);
        }

        static string Completion(ScienceInfo info) {
            if (!String.IsNullOrWhiteSpace(info.message)) return info.message;
            if (info.action == "import") return "已导入并复核独立环境。原有任务和新任务的选择均未更改。";
            if (info.action == "check") return "候选环境复核通过。已核对依赖、科学计算、绘图" + (info.notebook ? "和 Notebook 文档读写。" : "。");
            if (info.action == "activate") return info.overridden ? "已保存选择。显式设置的解释器仍优先。" : "已选用科研环境。现有会话和内核不变。";
            if (info.action == "reset") return "已切回原有解释器。独立环境和项目文件均已保留。";
            return "请仅导入来自可信发布者的离线组件。";
        }

        async Task Execute(string action) {
            if (busy || !Approved(action)) return;
            DesktopDispatcher();
            string folderPath = folder.Text;
            var expected = action == "import" ? verified : candidate;
            string proofPath = verificationFile;
            busy = true;
            int token = ++operation;
            UpdateButtons();
            Notice(action == "import" ? "正在离线导入并复核，请等待…" : "正在检查本机科研组件…");
            var progress = new Progress<string>(text => {
                if (!IsDisposed && busy && token == operation) Notice(text);
            });
            try {
                var result = await Task.Run(() => RunScience(action, folderPath, expected, progress, proofPath));
                if (IsDisposed) return;
                if (action == "verify") {
                    verified = result;
                    if (Result == SetupResult.Cancelled || Result == SetupResult.Error) Result = SetupResult.Opened;
                    Notice("已通过" + result.Verification + "校验。" + result.Summary + "。");
                } else {
                    Display(result);
                    if (action == "import") { verified = null; Result = SetupResult.Installed; }
                    if (action == "check" && Result != SetupResult.Saved) Result = SetupResult.Configured;
                    if (action == "activate" || action == "reset") Result = SetupResult.Saved;
                    Notice(Completion(result), result.status == "broken");
                }
            } catch (Exception ex) {
                if (IsDisposed) return;
                verified = null;
                if (candidate != null && (action == "check" || action == "activate" || action == "reset" || action == "status")) {
                    candidate.status = "broken";
                    if (candidate.selected) candidate.active = false;
                    Display(candidate);
                }
                Result = SetupResult.Error;
                Notice(ex.Message, true);
            } finally {
                busy = false;
                if (!IsDisposed) UpdateButtons();
            }
        }
    }
}
