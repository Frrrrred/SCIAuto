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
    sealed class ScienceProfile {
        public string python { get; set; }
        public string platform { get; set; }
        public string implementation { get; set; }
        public string abi { get; set; }
        internal string Target {
            get { return "Python " + python + " · " + platform + " · " + implementation +
                (String.IsNullOrEmpty(abi) ? "" : " · " + abi); }
        }
    }

    sealed class ScienceDiff {
        public int missing { get; set; }
        public int extra { get; set; }
        public int version { get; set; }
        public int artifact { get; set; }

        internal string Describe(string label) {
            if (missing == 0 && extra == 0 && version == 0 && artifact == 0)
                return label + "    包相同，平台或来源清单不同。";
            return label + "    缺少 " + missing + " · 多出 " + extra + " · 不同版本 " + version + " · 同版文件不同 " + artifact;
        }
    }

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
        public string candidateId { get; set; }
        public string candidateSha256 { get; set; }
        public string activeName { get; set; }
        public string candidateName { get; set; }
        public string trustSource { get; set; }
        public string message { get; set; }
        public string lockSha256 { get; set; }
        public string bundleSha256 { get; set; }
        public string activeMatch { get; set; }
        public string candidateMatch { get; set; }
        public string bundleMatch { get; set; }
        public ScienceDiff activeDiff { get; set; }
        public ScienceDiff candidateDiff { get; set; }
        public ScienceDiff bundleDiff { get; set; }
        public ScienceProfile profile { get; set; }
        public bool compatible { get; set; }
        public bool canReproduce { get; set; }

        internal bool ExactBundle {
            get { return canReproduce && compatible && bundleMatch == "match" &&
                ValidScienceHash(bundleSha256) && ValidScienceHash(lockSha256); }
        }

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

    static bool ValidCandidateId(string value) {
        return value != null && Regex.IsMatch(value, @"\Aenv-[0-9a-f]{16}\z");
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

    static string DependencyFile(string file, bool exporting) {
        if (String.IsNullOrEmpty(file) || !Regex.IsMatch(file, @"\A[A-Za-z]:\\") || file.IndexOf(':', 2) >= 0 ||
            !String.Equals(Path.GetExtension(file), ".json", StringComparison.OrdinalIgnoreCase))
            throw new IOException("请选择本机 JSON 依赖清单。");
        if (!exporting) return ScienceLocalPath(file, false);
        string full = Path.GetFullPath(file);
        ScienceLocalPath(Path.GetDirectoryName(full), true);
        if (full.StartsWith(Path.GetFullPath(stateDir).TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase))
            throw new IOException("请在工作台状态目录外保存依赖清单。");
        if (File.Exists(full) || Directory.Exists(full)) throw new IOException("文件已存在，请使用新文件名。");
        return full;
    }

    static ScienceInfo RunScience(string action, string folder, ScienceInfo expected, IProgress<string> progress,
                                  string verificationFile = null, string lockFile = null) {
        string python = SciencePython();
        string script = ScienceLocalPath(Path.Combine(root, "science_bundle.py"), false);
        VerifyHelper(ReadJson(Path.Combine(root, "components.json")), script, "scienceBundleSHA256");
        var args = new List<string> { "-IB", "-X", "utf8", script, "desktop", action, "--state", ScienceLocalPath(stateDir, true) };
        bool comparing = action == "compare-lock", exporting = action == "export-lock", reproducing = action == "reproduce";
        bool transfer = action == "import" || reproducing;
        bool bundle = action == "verify" || transfer || (comparing && !String.IsNullOrEmpty(folder));
        bool review = action == "check" || action == "activate" || exporting;
        bool pinned = transfer || review;
        string source = verificationFile == null ? "builtin" : "file";
        if (comparing || exporting || reproducing) {
            lockFile = DependencyFile(lockFile, exporting);
            args.AddRange(new[] { "--lock-file", lockFile });
        }
        if (reproducing) {
            if (expected == null || !expected.ExactBundle)
                throw new IOException("请先比对依赖清单与可信离线包。");
            args.AddRange(new[] { "--expected-lock-sha256", expected.lockSha256 });
        }
        if (bundle) {
            folder = ScienceLocalPath(folder, true);
            args.AddRange(new[] { "--bundle", folder });
            if (verificationFile != null)
                args.AddRange(new[] { "--verification-file", IndependentProof(folder, verificationFile) });
        }
        string hash = expected == null ? null : reproducing ? expected.bundleSha256 :
            bundle ? expected.sha256 : expected.candidateSha256;
        if (pinned) {
            if (!ValidScienceHash(hash) || (bundle && source != expected.trustSource))
                throw new IOException("先前的校验已失效，请重新校验组件包。");
            args.AddRange(new[] { bundle ? "--expected-sha256" : "--sha256", hash });
            if (review) {
                // Distinct environments can have exactly the same package manifest.
                if (!ValidCandidateId(expected.candidateId)) throw new IOException("未确认候选身份，请刷新后重试。");
                args.AddRange(new[] { "--expected-candidate-id", expected.candidateId });
            }
        } else if (!comparing && action != "verify" && action != "status" && action != "reset")
            throw new ArgumentException("未知组件操作。");
        if (transfer) args.Add("--trusted-wheels");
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
            if (comparing) {
                if (!ValidScienceHash(result.lockSha256) || result.packages < 1 ||
                    (bundle && (result.trustSource != source || !ValidScienceHash(result.bundleSha256))) ||
                    (!bundle && result.bundleMatch != "missing") ||
                    (result.canReproduce && (!bundle || !result.ExactBundle)))
                    throw new IOException("比对回执不完整，请重新选择清单和离线包。");
                return result; // sha256 identifies the candidate, which may differ from the bundle.
            }
            if (exporting && (!ValidScienceHash(result.lockSha256) || Digest(ScienceLocalPath(lockFile, false)) != result.lockSha256))
                throw new IOException("导出清单与回执不符，请重新导出。");
            if ((result.installed && !ValidCandidateId(result.candidateId)) ||
                (review && result.candidateId != expected.candidateId))
                throw new IOException("候选环境身份与回执不符，请刷新后重新复核。");
            if (reproducing && (result.lockSha256 != expected.lockSha256 || result.bundleSha256 != hash ||
                result.candidateId == expected.candidateId || result.selected))
                throw new IOException("复现回执与先前比对不符，请刷新并复核环境。");
            if ((bundle && (!ValidScienceHash(result.sha256) || result.trustSource != source || result.packages < 1)) ||
                (pinned && (hash != result.sha256 || result.packages < 1)))
                throw new IOException("组件回执与所选清单不一致，请刷新并重试。");
            if ((pinned && !bundle && result.candidateSha256 != hash) ||
                (transfer && (!result.installed || result.candidateSha256 != hash)) ||
                (action == "activate" && (!result.selected || result.activeSha256 != hash)) ||
                (action == "reset" && (result.active || result.selected || !String.IsNullOrEmpty(result.activeSha256))))
                throw new IOException("未确认环境变更，请刷新并复核。");
            return result;
        }
    }

    sealed class ScienceDialog : Form {
        const int dialogHeight = 606;
        readonly Func<string> choose, chooseProof, saveLock, openLock;
        readonly Func<string, bool> consent;
        readonly TextBox folder, proof;
        string verificationFile, comparedFile;
        readonly Label feedback, selection, contents, lockName, lockStatus;
        readonly Button verify, import, check, activate, reset, pick, pickProof, builtin, refresh, finish;
        readonly Button exportLock, compareLock, reproduce;
        readonly ToolTip hints = new ToolTip();
        readonly Color normal = Color.FromArgb(250, 250, 250);
        readonly Color muted = Color.FromArgb(181, 181, 181);
        ScienceInfo candidate, verified, comparison;
        bool busy;
        int operation;
        internal SetupResult Result { get; private set; }

        internal ScienceDialog(Func<string> picker = null, Func<string,bool> confirm = null,
                               float dpi = 0, Size? available = null, Func<string> proofPicker = null,
                               Func<string> saveLockPicker = null, Func<string> openLockPicker = null) {
            choose = picker ?? PickDirectory;
            chooseProof = proofPicker ?? PickProof;
            saveLock = saveLockPicker ?? SaveDependencies;
            openLock = openLockPicker ?? OpenDependencies;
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
            ClientSize = new Size(638, dialogHeight);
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
            exportLock = ActionButton("exportLock", "导出候选清单…", 430, 358, 182);
            hints.SetToolTip(exportLock, "复核候选环境，导出 Python 平台和依赖清单。安装包须另行提供。");
            Controls.Add(new Panel { Bounds = new Rectangle(26, 401, 586, 1), BackColor = Color.FromArgb(56,56,56) });
            Caption("lockHint", "仅复现 Python 依赖，不含代码、数据和驱动。环境比对依据最近复核记录。", 410, 23, normal);
            lockStatus = Caption("lockStatus", "", 437, 24, muted);
            compareLock = ActionButton("compareLock", "比对依赖清单…", 26, 470, 158);
            reproduce = ActionButton("reproduce", "隔离复现…", 194, 470, 135);
            lockName = Caption("lockName", "", 470, 32, muted);
            lockName.SetBounds(342, 470, 270, 32);
            ClearComparison();
            feedback = Caption("feedback", "", 507, 78, muted);
            feedback.Width = 480;
            finish = ActionButton("finish", "关闭", 524, 550, 88);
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
            exportLock.Click += async (s,e) => await BrowseDependencies(true);
            compareLock.Click += async (s,e) => await BrowseDependencies(false);
            reproduce.Click += async (s,e) => await Execute("reproduce", comparedFile);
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
            float fit = Math.Min((room.Width - 32) / 638f, (room.Height - 64f) / dialogHeight);
            float scale = Math.Max(1f, Math.Min(dpi / 96f, fit));
            Func<int, int> px = n => (int)Math.Round(n * scale);
            SuspendLayout();
            ClientSize = new Size(px(638), px(dialogHeight));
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
            exportLock.Enabled = check.Enabled;
            compareLock.Enabled = !busy;
            reproduce.Enabled = !busy && comparison != null && comparison.ExactBundle;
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

        string SaveDependencies() {
            using (var dialog = new SaveFileDialog {
                Title = "复核候选环境并导出依赖清单", Filter = "依赖清单|*.json", FileName = "sciauto-dependencies.json",
                InitialDirectory = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments),
                DefaultExt = "json", OverwritePrompt = false, RestoreDirectory = true, DereferenceLinks = false
            }) return dialog.ShowDialog(this) == DialogResult.OK ? dialog.FileName : null;
        }

        string OpenDependencies() {
            using (var dialog = new OpenFileDialog {
                Title = "选择已导出的依赖清单", Filter = "依赖清单|*.json",
                CheckFileExists = true, RestoreDirectory = true, DereferenceLinks = false
            }) return dialog.ShowDialog(this) == DialogResult.OK ? dialog.FileName : null;
        }

        async Task BrowseDependencies(bool exporting) {
            try {
                string file = exporting ? saveLock() : openLock();
                if (file == null) return;
                await Execute(exporting ? "export-lock" : "compare-lock", file);
            } catch (Exception ex) {
                ClearComparison();
                UpdateButtons();
                Notice(ex.Message, true);
            }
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
                ClearComparison();
                UpdateButtons();
                Notice(ex.Message, true);
            }
        }

        bool Confirm(string text) {
            return MessageBox.Show(this, text, "SCIAuto · 科研组件", MessageBoxButtons.YesNo,
                MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) == DialogResult.Yes;
        }

        bool Approved(string action) {
            if (action == "reproduce") return comparison != null && comparison.ExactBundle && consent(
                "按以下清单在独立环境复现 Python 依赖？\n\n" + comparedFile + "\n" + folder.Text + "\n" +
                comparison.Summary + "，已通过" + comparison.Verification + "校验。\n\n" +
                "组件代码将以当前用户权限运行。虚拟环境不能阻止文件访问。新建环境将成为候选，不自动选用，已有环境保留。");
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

        void ClearComparison() {
            comparison = null;
            comparedFile = null;
            lockName.Text = "";
            hints.SetToolTip(lockName, "");
            lockStatus.Text = "可直接比对依赖清单。要复现，请先在上方选择可信离线包。";
            hints.SetToolTip(lockStatus, lockStatus.Text);
        }

        static string MatchText(string status) {
            switch (status) {
                case "match": return "一致";
                case "different": return "不一致";
                case "missing": return "无记录";
                case "broken": return "异常";
                case "overridden": return "外部指定";
                default: return "未知";
            }
        }

        void DisplayComparison(ScienceInfo info, string file) {
            comparison = info;
            comparedFile = file;
            lockName.Text = Path.GetFileName(file);
            hints.SetToolTip(lockName, file);
            lockStatus.Text = "已选 " + MatchText(info.activeMatch) + " · 候选 " + MatchText(info.candidateMatch) +
                " · 离线包 " + (info.bundleMatch == "missing" ? "未选择" : MatchText(info.bundleMatch)) +
                " · Python " + (info.compatible ? "兼容" : "不兼容");
            hints.SetToolTip(lockStatus, lockStatus.Text);
            var lines = new List<string>();
            if (!info.compatible) lines.Add(info.profile == null ? "请使用相同平台、Python 次版本和 ABI。" :
                "请使用清单指定的环境    " + info.profile.Target);
            else if (!info.ExactBundle) lines.Add("请在上方选择与清单完全一致的可信离线包，再重新比对。");
            else lines.Add(info.Summary + "。隔离复现将新建候选环境，不改变当前选择。");
            if (info.bundleMatch == "different" && info.bundleDiff != null) lines.Add(info.bundleDiff.Describe("离线包"));
            if (info.activeMatch == "different" && info.activeDiff != null) lines.Add(info.activeDiff.Describe("已选"));
            if (info.candidateMatch == "different" && info.candidateDiff != null) lines.Add(info.candidateDiff.Describe("候选"));
            Notice(String.Join("\n", lines));
        }

        static string Completion(ScienceInfo info) {
            if (!String.IsNullOrWhiteSpace(info.message)) return info.message;
            if (info.action == "export-lock") return "已复核候选并导出依赖清单。离线组件包须另行提供。";
            if (info.action == "reproduce") return "已隔离复现并复核新的候选环境。当前选择不变。";
            if (info.action == "import") return "已导入并复核独立环境。原有任务和新任务的选择均未更改。";
            if (info.action == "check") return "候选环境复核通过。已核对依赖、科学计算、绘图" + (info.notebook ? "和 Notebook 文档读写。" : "。");
            if (info.action == "activate") return info.overridden ? "已保存选择。显式设置的解释器仍优先。" : "已选用科研环境。现有会话和内核不变。";
            if (info.action == "reset") return "已切回原有解释器。独立环境和项目文件均已保留。";
            return "请仅导入来自可信发布者的离线组件。";
        }

        async Task Execute(string action, string lockFile = null) {
            if (busy || !Approved(action)) return;
            DesktopDispatcher();
            string folderPath = folder.Text;
            var expected = action == "import" ? verified : action == "reproduce" ? comparison : candidate;
            string proofPath = verificationFile;
            ClearComparison();
            busy = true;
            int token = ++operation;
            UpdateButtons();
            Notice(action == "import" ? "正在离线导入并复核，请等待…" :
                action == "reproduce" ? "正在离线复现并复核，请等待…" :
                action == "export-lock" ? "正在复核候选并导出依赖清单…" :
                action == "compare-lock" ? "正在核对依赖清单与本机记录…" : "正在检查本机科研组件…");
            var progress = new Progress<string>(text => {
                if (!IsDisposed && busy && token == operation) Notice(text);
            });
            ScienceInfo refreshed = null;
            try {
                var result = await Task.Run(() => {
                    try { return RunScience(action, folderPath, expected, progress, proofPath, lockFile); }
                    catch {
                        // A failed probe may have withdrawn the candidate's health receipt.
                        if (action == "export-lock" || action == "reproduce") {
                            try { refreshed = RunScience("status", null, null, new Progress<string>()); }
                            catch (Exception) { refreshed = null; }
                        }
                        throw;
                    }
                });
                if (IsDisposed) return;
                if (action == "verify") {
                    verified = result;
                    if (Result == SetupResult.Cancelled || Result == SetupResult.Error) Result = SetupResult.Opened;
                    Notice("已通过" + result.Verification + "校验。" + result.Summary + "。");
                } else if (action == "compare-lock") {
                    DisplayComparison(result, lockFile);
                    Result = SetupResult.Compared;
                } else {
                    Display(result);
                    if (action == "export-lock") Result = SetupResult.Exported;
                    if (action == "import" || action == "reproduce") { verified = null; Result = SetupResult.Installed; }
                    if (action == "check" && Result != SetupResult.Saved) Result = SetupResult.Configured;
                    if (action == "activate" || action == "reset") Result = SetupResult.Saved;
                    Notice(Completion(result), result.status == "broken");
                }
            } catch (Exception ex) {
                if (IsDisposed) return;
                if (action != "export-lock") verified = null;
                if (action == "export-lock" || action == "reproduce") {
                    if (refreshed != null) Display(refreshed);
                    else {
                        candidate = null;
                        selection.Text = "无法确认当前选择，请刷新。";
                        contents.Text = "候选环境状态待核实。";
                    }
                }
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
