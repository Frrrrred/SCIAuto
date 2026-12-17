using System;
using System.Collections.Generic;
using System.Drawing;
using System.Linq;
using System.Threading.Tasks;
using System.Windows.Forms;

// No dependency on WebView2, Docker, a running workbench, or the installation directory.
internal sealed class LoopbackDialog : Form {
    readonly string state, selected;
    string runtime;
    LoopbackRuntime probe;
    bool busy, changed, canUndo;
    readonly ListView items = new ListView();
    readonly TextBox path = new TextBox();
    readonly Button check, test, action, done;
    readonly Label status = new Label();
    static readonly Color Ink = Color.FromArgb(29, 39, 51), Muted = Color.FromArgb(79, 92, 106);
    static readonly Color Green = Color.FromArgb(13, 107, 90), Amber = Color.FromArgb(152, 81, 18);

    internal static bool Open(IWin32Window owner, string stateDir, string selectedPython) {
        using (var dialog = new LoopbackDialog(stateDir, selectedPython)) {
            dialog.ShowDialog(owner);
            return dialog.changed;
        }
    }

    internal LoopbackDialog(string stateDir, string selectedPython) {
        state = stateDir;
        selected = selectedPython;
        Text = "本机连接诊断与防火墙设置   ·   SCIAuto";
        Font = new Font("Microsoft YaHei UI", 9.5f);
        BackColor = Color.White;
        ForeColor = Ink;
        ShowIcon = ShowInTaskbar = MinimizeBox = MaximizeBox = false;
        StartPosition = FormStartPosition.CenterParent;
        AutoScaleDimensions = new SizeF(96, 96);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(708, 494);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        var header = new Label { Text = "本机连接诊断与防火墙设置", Font = new Font(Font.FontFamily, 15, FontStyle.Bold) };
        Add(header, 24, 18, 400, 36);
        Add(new Label { Text = "检查工作台、CC Switch 和 SCIAutoMemory。检测不会修改设置，修复需逐项确认。", ForeColor = Muted },
            26, 60, 660, 28);
        items.View = View.Details;
        items.MultiSelect = items.HideSelection = false;
        items.FullRowSelect = true;
        items.HeaderStyle = ColumnHeaderStyle.Nonclickable;
        items.Columns.Add("服务或规则", 169);
        items.Columns.Add("TCP 端口", 102);
        items.Columns.Add("进程 ID", 100);
        items.Columns.Add("检测结果", 252);
        items.SelectedIndexChanged += delegate { Selection(); };
        Add(items, 26, 94, 656, 178);
        path.Multiline = path.ReadOnly = true;
        path.ScrollBars = ScrollBars.Vertical;
        path.BorderStyle = BorderStyle.None;
        path.BackColor = Color.FromArgb(244, 247, 249);
        path.ForeColor = Muted;
        Add(path, 26, 280, 656, 57);
        Add(status, 26, 349, 656, 73);
        check = ButtonAt("重新检测", 26, 102);
        test = ButtonAt("自检专用 Python", 138, 164);
        action = ButtonAt("修复所选连接…", 413, 155);
        action.Name = "apply";
        action.EnabledChanged += delegate { action.BackColor = action.Enabled ? Green : Color.FromArgb(232, 238, 241); };
        action.ForeColor = Color.White;
        action.FlatAppearance.BorderSize = 0;
        done = ButtonAt("关闭", 578, 104);
        action.Enabled = test.Enabled = false;
        check.Click += async delegate { await RefreshAsync(""); };
        test.Click += async delegate { await SelfTestAsync(); };
        action.Click += async delegate { await ChangeAsync(); };
        done.Click += delegate { Close(); };
        Shown += async delegate { await RefreshAsync(""); };
        FormClosing += (s, e) => { if (busy && e.CloseReason == CloseReason.UserClosing) e.Cancel = true; };
        FormClosed += delegate { if (probe != null) probe.Dispose(); };
        CancelButton = done;
    }

    protected override void OnLoad(EventArgs e) {
        base.OnLoad(e);
        Fit(Screen.FromControl(this).WorkingArea);
    }

    internal void Fit(Rectangle area) {
        var frame = new Size(Width - ClientSize.Width, Height - ClientSize.Height);
        int fullHeight = Math.Max(ClientSize.Height, done.Bottom + 10);
        int fullWidth = Math.Max(ClientSize.Width, done.Right + 10);
        if (fullWidth + frame.Width <= area.Width && fullHeight + frame.Height <= area.Height &&
            fullWidth == ClientSize.Width && fullHeight == ClientSize.Height) return;
        // Keep the action row visible on shorter displays. Scroll the results first.
        int shrink = Math.Min(Math.Max(fullHeight + frame.Height - area.Height, 0), items.Height / 3);
        if (shrink > 0) {
            foreach (Control c in Controls) if (c.Top >= items.Bottom) c.Top -= shrink;
            items.Height -= shrink;
            fullHeight -= shrink;
        }
        Size = new Size(Math.Min(fullWidth + frame.Width, area.Width), Math.Min(fullHeight + frame.Height, area.Height));
        if (fullWidth > ClientSize.Width || fullHeight > ClientSize.Height) {
            AutoScroll = true;
            AutoScrollMinSize = new Size(fullWidth, fullHeight);
        }
        Location = new Point(area.Left + (area.Width - Width) / 2, area.Top + (area.Height - Height) / 2);
    }

    void Add(Control c, int x, int y, int w, int h) {
        c.SetBounds(x, y, w, h);
        Controls.Add(c);
    }

    Button ButtonAt(string text, int left, int width) {
        var button = new Button { FlatStyle = FlatStyle.Flat, Text = text, Cursor = Cursors.Hand };
        button.FlatAppearance.BorderColor = Color.FromArgb(206, 215, 222);
        Add(button, left, 429, width, 40);
        return button;
    }

    void Selection() {
        if (action == null) return;
        var row = items.SelectedItems.Count == 1 ? items.SelectedItems[0] : null;
        var req = row == null ? null : row.Tag as LoopbackRequest;
        bool rule = req != null && !String.IsNullOrEmpty(req.name);
        path.Text = req == null ? "选择服务查看程序路径。要撤销规则，请在「已保存的规则」中按端口选择。" :
                    row.Text + "   ·   127.0.0.1   ·   TCP " + req.scope + Environment.NewLine + req.program +
                    (rule ? Environment.NewLine + req.name : "");
        action.Text = rule ? "撤销所选规则…" : "修复所选连接…";
        action.Enabled = !busy && canUndo && req != null && (rule || (row.Group != null && row.Group.Name == "failed"));
    }

    void Lock(string message) {
        busy = true;
        check.Enabled = test.Enabled = done.Enabled = action.Enabled = items.Enabled = false;
        status.ForeColor = Muted;
        status.Text = message;
    }

    void Row(string title, string result, LoopbackRequest req, string group, Color color) {
        var row = new ListViewItem(title) { Tag = req, ForeColor = color, Group = items.Groups[group] };
        row.SubItems.Add(req == null ? "—" : req.scope);
        row.SubItems.Add(req == null || req.pid == 0 ? "—" : req.pid.ToString());
        row.SubItems.Add(result);
        items.Items.Add(row);
    }

    async Task ShowEndpointAsync(LoopbackEndpoint endpoint) {
        var plan = LoopbackRepair.Plan(endpoint);
        if (plan == null) return;
        bool reachable = await Task.Run(() => LoopbackProbe.Connect(endpoint.Port));
        bool ready = true;
        if (reachable && endpoint.IsMemory)
            ready = await Task.Run(() => LoopbackDocker.ServiceReady(endpoint));
        if (!await Task.Run(() => LoopbackProbe.StillOwns(endpoint))) return;
        var label = probe != null && endpoint == probe.Endpoint ? "配对自检" : plan.Label;
        if (!reachable) Row(label, "有监听，连接失败", plan, "failed", Amber);
        else if (!ready) Row(label, "端口可达，服务未就绪", plan, "waiting", Amber);
        else Row(label, endpoint.IsMemory ? "服务已就绪" : "连接正常", plan, "ok", Green);
    }

    async Task RefreshAsync(string outcome) {
        Lock("正在核对进程、监听端口和本工具保存的规则…");
        items.Items.Clear();
        items.Groups.Clear();
        items.Groups.Add("failed", "连接失败   ·   可检查防火墙");
        items.Groups.Add("waiting", "检查服务状态   ·   无需放行端口");
        items.Groups.Add("ok", "当前连接");
        items.Groups.Add("rules", "已保存的规则   ·   按端口撤销");
        runtime = null;
        canUndo = false;
        var history = Task.Run(() => {
            try { return LoopbackPolicy.List(); } catch { return null; }
        });
        string note;
        try {
            var endpoints = await Task.Run(() => LoopbackProbe.Discover(state));
            if (probe != null && LoopbackProbe.StillOwns(probe.Endpoint)) endpoints.Add(probe.Endpoint);
            if (!endpoints.Any(e => e.Kind == "cc"))
                Row("CC Switch", "未发现可核验的回环监听", null, "ok", Muted);
            if (!endpoints.Any(e => e.Kind == "bridge" || e.Kind == "local")) {
                try { runtime = await Task.Run(() => LoopbackRuntime.Find(state, selected)); } catch { }
                Row("SCIAuto", runtime != null ? "未监听，可自检专用 Python" : "未发现可核验的运行服务", null, "ok", Muted);
            }
            foreach (var endpoint in endpoints) await ShowEndpointAsync(endpoint);
            if (!endpoints.Any(e => e.IsMemory))
                Row("SCIAutoMemory", "未运行或未核实本机映射", null, "ok", Muted);
            else if (!endpoints.Any(e => e.MemoryPort == 8888))
                Row("记忆 API", "未核实本机端口映射", null, "ok", Muted);
            else if (!endpoints.Any(e => e.MemoryPort == 9999))
                Row("记忆控制台", "未核实本机端口映射", null, "ok", Muted);
            bool failed = items.Groups["failed"].Items.Count > 0;
            bool waiting = items.Groups["waiting"].Items.Count > 0;
            status.ForeColor = failed || waiting ? Amber : Ink;
            note = failed ? "选择失败项，点击「修复所选连接…」核对程序和端口。只允许本机访问，验证失败自动撤销。" :
                waiting ? "记忆端口可以连接。请检查 SCIAutoMemory 是否已启动完成，再重新检测。" :
                !endpoints.Any(e => e.Kind == "cc") ? "请启动 CC Switch 并确认已开启仅限本机的 IPv4 代理，再重新检测。" :
                runtime != null ? "若配对服务启动失败，可点击「自检专用 Python」临时测试回环连接。" :
                "检测不会发送模型请求。请在 CC Switch 设置里单独检测并同步模型目录。";
        } catch {
            note = "未能读取本机服务状态，请重新检测。";
        }
        var rules = await history;
        canUndo = rules != null;
        if (canUndo) {
            foreach (var rule in rules) Row(rule.Label, "已保存，选择后可撤销", rule, "rules", Ink);
        } else {
            status.ForeColor = Amber;
            note = "无法核对可撤销规则，已暂停修复。请检查 Windows 防火墙服务和本机策略。";
        }
        status.Text = String.IsNullOrEmpty(outcome) ? note : outcome + "\n" + note;
        busy = false;
        done.Enabled = check.Enabled = items.Enabled = true;
        test.Enabled = runtime != null && probe == null;
        if (canUndo && items.Groups["failed"].Items.Count > 0) {
            var first = items.Groups["failed"].Items[0];
            first.Selected = true;
            first.EnsureVisible();
        }
        Selection();
    }

    bool Confirm(string message) {
        if (InvokeRequired) return (bool)Invoke(new Func<string, bool>(Confirm), message);
        return MessageBox.Show(this, message, Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question,
                               MessageBoxDefaultButton.Button2) == DialogResult.Yes;
    }

    async Task SelfTestAsync() {
        if (busy || runtime == null || !Confirm("用以下专用解释器临时监听一个随机本机端口进行配对自检？\n\n" +
                runtime + "\n\n关闭窗口即退出，不启动工作台。修改防火墙仍需另行确认。")) return;
        Lock("正在核对专用 Python 并创建临时回环监听…");
        try { probe = await Task.Run(() => new LoopbackRuntime(state, runtime)); }
        catch { probe = null; }
        await RefreshAsync(probe == null ? "专用 Python 自检启动失败，请在运行环境中检查解释器。" :
                            "临时配对自检将在关闭此窗口后退出。");
    }

    async Task ChangeAsync() {
        if (busy || !action.Enabled || items.SelectedItems.Count != 1) return;
        var request = (LoopbackRequest)items.SelectedItems[0].Tag;
        var undo = !String.IsNullOrEmpty(request.name);
        Lock("正在核对所选项。请查看确认窗口和 Windows 管理员授权提示…");
        var repair = new LoopbackRepair(LoopbackProbe.StillOwns, LoopbackProbe.Connect, LoopbackPolicy.Execute);
        int result;
        try {
            result = await Task.Run(() => undo ? repair.Remove(request, Confirm) : repair.Apply(request, Confirm));
            if (result == 0) {
                changed = true;
                if (request.kind == "bridge") {
                    try { LoopbackRuntime.SavePort(state, request); }
                    catch { result = undo ? 19 : 18; }
                }
            }
        } catch { result = 16; }
        await RefreshAsync(LoopbackRepair.Result(result, undo));
    }
}
