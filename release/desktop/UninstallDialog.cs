using System;
using System.Collections.Generic;
using System.Drawing;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using CheckGlyph = System.Windows.Forms.VisualStyles.CheckBoxState;
using RadioState = System.Windows.Forms.VisualStyles.RadioButtonState;

// Presentation only. The caller owns inspection, revalidation and removal.
internal static class UninstallDialog {
    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);

    static readonly Color Ink = Color.FromArgb(23,23,23);
    static readonly Color Muted = Color.FromArgb(180,180,180);
    static readonly Color Paper = Color.FromArgb(250,250,250);
    static readonly Color Surface = Color.FromArgb(33,33,33);

    internal static float Dpi() {
        using (var screen = Graphics.FromHwnd(IntPtr.Zero)) return screen.DpiX;
    }

    internal static void Style(Form form, int fontSize) {
        form.Text = "卸载 SCIAuto";
        form.AutoScaleMode = AutoScaleMode.None;
        form.Font = new Font("Microsoft YaHei UI", fontSize, FontStyle.Regular, GraphicsUnit.Pixel);
        form.BackColor = Ink;
        form.ForeColor = Paper;
        form.FormBorderStyle = FormBorderStyle.FixedSingle;
        form.StartPosition = FormStartPosition.CenterScreen;
        form.MaximizeBox = false;
        form.ShowIcon = false;
        form.HandleCreated += delegate {
            try {
                int dark = 1;
                DwmSetWindowAttribute(form.Handle,20,ref dark,sizeof(int));
            } catch (DllNotFoundException) {
            } catch (EntryPointNotFoundException) { }
        };
    }

    internal static Button Action(Form form, string name, string text, bool primary, Rectangle bounds) {
        var button = new InstallWindow.ActionButton(primary) { Name=name, Text=text, Bounds=bounds };
        form.Controls.Add(button);
        return button;
    }

    internal static TextBox Readout(string name, string value, Rectangle bounds, bool scroll) {
        return new TextBox { Name=name, Multiline=true, Text=value.Replace("\r\n","\n").Replace("\n",Environment.NewLine),
            Bounds=bounds, ReadOnly=true,
            WordWrap=true, BorderStyle=BorderStyle.None, BackColor=Surface, ForeColor=Paper,
            ScrollBars=scroll ? ScrollBars.Vertical : ScrollBars.None, ShortcutsEnabled=true };
    }

    // WinForms draws disabled captions in a dark system color even on a dark window.
    static void UnavailableLabel(ButtonBase button, Graphics graphics, int glyphWidth) {
        int left = glyphWidth+5;
        var flags = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix;
        int width = button.Width-left;
        int height = TextRenderer.MeasureText(graphics,button.Text,button.Font,new Size(width,Int32.MaxValue),flags).Height;
        TextRenderer.DrawText(graphics,button.Text,button.Font,
            new Rectangle(left,Math.Max(0,(button.Height-height)/2),width,button.Height),Muted,flags);
    }

    sealed class ModeButton : RadioButton {
        protected override void OnPaint(PaintEventArgs e) {
            if (Enabled) { base.OnPaint(e); return; }
            var glyph = RadioButtonRenderer.GetGlyphSize(e.Graphics,RadioState.UncheckedDisabled);
            RadioButtonRenderer.DrawRadioButton(e.Graphics,new Point(0,(Height-glyph.Height)/2),RadioState.UncheckedDisabled);
            UnavailableLabel(this,e.Graphics,glyph.Width);
        }
    }

    sealed class OptionButton : CheckBox {
        protected override void OnPaint(PaintEventArgs e) {
            if (Enabled) { base.OnPaint(e); return; }
            var glyph = CheckBoxRenderer.GetGlyphSize(e.Graphics,CheckGlyph.UncheckedDisabled);
            CheckBoxRenderer.DrawCheckBox(e.Graphics,new Point(0,(Height-glyph.Height)/2),CheckGlyph.UncheckedDisabled);
            UnavailableLabel(this,e.Graphics,glyph.Width);
        }
    }

    internal static string[] Choose(UninstallPlan plan) {
        using (var window = new Window(plan,Dpi(),Screen.FromPoint(Cursor.Position).WorkingArea.Size)) {
            window.ShowDialog();
            return window.Selection;
        }
    }

    internal static void Completed(string message, bool warning, Action<IWin32Window> save=null) {
        using (var window = ResultWindow(message,warning,save)) window.ShowDialog();
    }

    internal static Form ResultWindow(string message, bool warning, Action<IWin32Window> save=null) {
        Size room = Screen.FromPoint(Cursor.Position).WorkingArea.Size;
        float scale = Math.Max(1,Math.Min(Dpi()/96f,Math.Min((room.Width-32)/510f,(room.Height-72)/252f)));
        Func<int,int> px = value => (int)Math.Round(value * scale);
        var form = new Form();
        Style(form,px(13));
        form.ClientSize = new Size(px(510),px(252));
        form.Controls.Add(new Label { Text=warning ? "卸载结果需要核对" : "卸载完成",
            Font=new Font(form.Font.FontFamily,px(19),FontStyle.Bold,GraphicsUnit.Pixel),
            Bounds=new Rectangle(px(22),px(18),px(460),px(32)) });
        form.Controls.Add(Readout("message",message,new Rectangle(px(22),px(60),px(466),px(120)),true));
        if (save!=null) {
            var report = Action(form,"save","保存报告",false,new Rectangle(px(276),px(198),px(108),px(34)));
            report.Click += delegate { save(form); };
        }
        var close = Action(form,"close","关闭",true,new Rectangle(px(394),px(198),px(94),px(34)));
        close.Click += delegate { form.Close(); };
        form.AcceptButton = form.CancelButton = close;
        form.ActiveControl = close;
        return form;
    }

    internal sealed class Window : Form {
        readonly UninstallPlan plan;
        readonly UninstallOption[] options;
        readonly UninstallOption rebuild;
        readonly HashSet<string> custom = new HashSet<string>();
        readonly Panel body, modes, details;
        readonly Button tools, next, back, cancel, confirm;
        readonly CheckBox acknowledge;
        readonly RadioButton app, reinstall, other;
        readonly Label heading, estimate;
        readonly float scale;
        readonly int margin, contentWidth;
        int line;
        UninstallOption[] reviewed;
        internal string[] Selection { get; private set; }

        int Px(int value) { return (int)Math.Round(value * scale); }

        internal Window(UninstallPlan plan, float dpi, Size room) {
            this.plan = plan;
            options = plan.Options ?? new UninstallOption[0];
            rebuild = options.FirstOrDefault(o => o.Id=="rebuild");
            scale = Math.Max(1,Math.Min(dpi/96f,Math.Min((room.Width-32)/600f,(room.Height-72)/420f)));
            Style(this,Px(13));
            ClientSize = new Size(Math.Min(room.Width-32,Px(670)), Math.Min(room.Height-72,Px(528)));
            margin = Px(22);
            contentWidth = ClientSize.Width-2*margin-SystemInformation.VerticalScrollBarWidth;
            heading = new Label { Font=new Font(Font.FontFamily,Px(20),FontStyle.Bold,GraphicsUnit.Pixel),
                Bounds=new Rectangle(margin,Px(15),contentWidth-Px(124),Px(34)) };
            body = new Panel { Name="body", AutoScroll=true, Left=margin, Top=Px(58), Width=ClientSize.Width-2*margin };
            modes = new Panel { Width=contentWidth, Height=Px(40) };
            details = new Panel { Width=contentWidth };
            body.Controls.AddRange(new Control[] { modes, details });
            app = Mode("modeApp","仅卸载应用（推荐）",0,193);
            reinstall = Mode("modeReinstall","为重新安装做准备",193,190);
            other = Mode("modeCustom","自定义卸载",383,145);
            reinstall.Enabled = rebuild!=null && Available(rebuild);
            app.Checked = true;
            estimate = new Label { Name="estimate", TextAlign=ContentAlignment.MiddleLeft, ForeColor=Paper,
                Bounds=new Rectangle(margin,ClientSize.Height-Px(56),ClientSize.Width-2*margin-Px(304),Px(36)) };
            acknowledge = new CheckBox { Name="acknowledge", Text="我已核对卸载范围",
                Bounds=new Rectangle(margin,estimate.Top-Px(38),contentWidth,Px(30)) };
            Controls.AddRange(new Control[] { heading, body, estimate, acknowledge });
            int right = ClientSize.Width-margin;
            tools = Action(this,"tools","迁移与空间",false,new Rectangle(right-Px(116),Px(14),Px(116),Px(34)));
            tools.Enabled = plan.Tools!=null;
            tools.Click += delegate { if (reviewed==null && plan.Tools!=null) plan.Tools(this); };
            back = Action(this,"back","返回",false,new Rectangle(right-Px(288),estimate.Top,Px(80),Px(36)));
            cancel = Action(this,"cancel","取消",false,new Rectangle(right-Px(198),estimate.Top,Px(80),Px(36)));
            next = Action(this,"next","下一步",true,new Rectangle(right-Px(108),estimate.Top,Px(108),Px(36)));
            confirm = Action(this,"confirm","确认卸载",true,next.Bounds);
            CancelButton = cancel;
            cancel.Click += delegate { Close(); };
            next.Click += delegate { Review(true); };
            back.Click += delegate { Review(false); };
            acknowledge.CheckedChanged += delegate { confirm.Enabled = acknowledge.Checked; };
            confirm.Click += delegate {
                if (reviewed==null || (NeedsConsent() && !acknowledge.Checked)) return;
                Selection = reviewed.Select(o => o.Id).ToArray();
                Close();
            };
            foreach (RadioButton mode in modes.Controls)
                mode.CheckedChanged += delegate(object sender, EventArgs args) {
                    if (((RadioButton)sender).Checked) Render();
                };
            Review(false);
        }

        // No implicit destructive action. Keyboard users can focus the button and use Space.
        protected override bool ProcessDialogKey(Keys keyData) {
            if (reviewed!=null && (keyData & Keys.KeyCode)==Keys.Enter) return true;
            return base.ProcessDialogKey(keyData);
        }

        RadioButton Mode(string name, string title, int x, int width) {
            var mode = new ModeButton { Name=name, Text=title, Bounds=new Rectangle(Px(x),0,Px(width),Px(30)) };
            modes.Controls.Add(mode);
            return mode;
        }

        static bool Available(UninstallOption option) {
            return String.IsNullOrEmpty(option.Unavailable);
        }

        UninstallOption[] Chosen() {
            return options.Where(o => Available(o) &&
                (reinstall.Checked ? o==rebuild : other.Checked && custom.Contains(o.Id))).ToArray();
        }

        bool NeedsConsent() {
            return reviewed!=null && reviewed.Any(o => o.Id!="rebuild");
        }

        void Review(bool review) {
            reviewed = review ? Chosen() : null;
            // Move focus out of the scrolling panel before hiding or replacing its controls.
            ActiveControl = cancel;
            heading.Text = review ? "复核卸载范围" : "卸载 SCIAuto";
            tools.Visible = modes.Visible = next.Visible = !review;
            back.Visible = confirm.Visible = review;
            acknowledge.Checked = false;
            acknowledge.Visible = NeedsConsent();
            confirm.Enabled = !NeedsConsent();
            body.Height = (NeedsConsent() ? acknowledge.Top : estimate.Top)-body.Top-Px(12);
            Render();
            ActiveControl = review ? (Control)back : modes.Controls.OfType<RadioButton>().Single(r=>r.Checked);
            body.AutoScrollPosition = Point.Empty;
        }

        void Estimate() {
            var items = reviewed ?? Chosen();
            long bytes = plan.ApplicationBytes+items.Sum(o => o.Bytes);
            long count = plan.ApplicationCount+items.Sum(o => (long)o.Count);
            estimate.Text = "预计释放  "+MaintenanceReport.Size(bytes)+"   ·   "+count+" 个文件";
        }

        int Measure(string text, int width) {
            return TextRenderer.MeasureText(text,Font,new Size(width,Int32.MaxValue),
                TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix).Height;
        }

        void Note(string text, bool bright=false, string name="") {
            if (String.IsNullOrEmpty(text)) return;
            int height = Math.Max(Font.Height,Measure(text,contentWidth-Px(4)))+Px(3);
            details.Controls.Add(new Label { Name=name, Text=text, ForeColor=bright ? Paper : Muted, UseMnemonic=false,
                Bounds=new Rectangle(0,line,contentWidth,height) });
            line += height+Px(5);
        }

        void PathLine(string name, string title, string value, bool list=false) {
            if (String.IsNullOrEmpty(value)) return;
            int left = Px(91);
            int width = contentWidth-left;
            int limit = list ? Px(94) : Px(78);
            details.Controls.Add(new Label { Text=title, ForeColor=Muted, Bounds=new Rectangle(0,line,left,Px(24)) });
            var field = Readout(name,value,new Rectangle(left,line,width,limit),false);
            details.Controls.Add(field);
            // The native edit control wraps unbroken Windows paths differently from DrawText.
            // Measure actual display lines, skipping measurement for long preservation lists.
            int rows = value.Length>512 ? Int32.MaxValue : field.GetLineFromCharIndex(field.TextLength-1)+1;
            if (rows>(limit-Px(5))/Font.Height) field.ScrollBars=ScrollBars.Vertical;
            else field.Height = rows*Font.Height+Px(5);
            line += field.Height+Px(8);
        }

        void Option(UninstallOption option, bool editable) {
            string title = option.Title+"   ·   "+MaintenanceReport.Size(option.Bytes);
            if (option.Count>0) title += "（"+option.Count+" 个文件）";
            if (editable) {
                int height = Math.Max(Px(26),Measure(title,contentWidth-Px(40))+Px(6));
                var check = new OptionButton { Name="option-"+option.Id, Text=title, UseMnemonic=false,
                    Enabled=Available(option), Checked=Available(option) && custom.Contains(option.Id),
                    Bounds=new Rectangle(0,line,contentWidth,height) };
                check.CheckedChanged += delegate {
                    if (check.Checked && check.Enabled) custom.Add(option.Id);
                    else custom.Remove(option.Id);
                    Estimate();
                };
                details.Controls.Add(check);
                line += height+Px(2);
            } else Note(title,true);
            Note(Available(option) ? option.Description : "不可选　"+option.Unavailable);
            PathLine("path-"+option.Id,"相关路径",option.Path);
            line += Px(6);
        }

        void Jump(string name, string title, int count, int left) {
            var jump = new InstallWindow.ActionButton(false) {
                Name="jump-"+name, Text=title+"（"+count+"）",
                Bounds=new Rectangle(left,line,Px(166),Px(30)) };
            jump.Click += delegate {
                var section = details.Controls[name];
                details.SelectNextControl(section,true,true,true,false);
                var path = ActiveControl as TextBox;
                if (path!=null) path.Select(0,0);
                body.AutoScrollPosition = new Point(0,details.Top-body.AutoScrollPosition.Y+section.Top);
            };
            details.Controls.Add(jump);
        }

        void Choices(UninstallOption[] retained) {
            bool editable = reviewed==null;
            var items = reviewed ?? options;
            var deep = items.Where(o => o.Deep && Available(o)).ToArray();
            if (deep.Length>0) Jump("deep","查看深度清理",deep.Length,0);
            if (retained.Length>0) Jump("retained","查看保护项",retained.Length,deep.Length>0 ? Px(176) : 0);
            if (deep.Length+retained.Length>0) line += Px(40);
            foreach (var item in items.Where(o => !o.Deep)) Option(item,editable);
            if (deep.Length==0) return;
            Note("深度清理　·　"+deep.Length+" 项",true,"deep");
            foreach (var item in deep) Option(item,editable);
        }

        void ProtectedItems(UninstallOption[] retained) {
            if (retained.Length==0) return;
            line += Px(8);
            Note("只读保护　·　以下内容将保留，不计入预计释放空间",true,"retained");
            foreach (var item in retained) {
                string size = item.RetainedBytes<0 ? "大小未知" : "保留 "+MaintenanceReport.Size(item.RetainedBytes);
                Note(item.Title+"   ·   "+size,true,"retained-"+item.Id);
                string reason = item.Unavailable;
                if (!String.IsNullOrEmpty(item.Description) && item.Description!=reason)
                    reason += " "+item.Description;
                Note(reason,false,"reason-"+item.Id);
                PathLine("path-"+item.Id,"保留路径",item.Path);
                line += Px(6);
            }
        }

        void Render() {
            bool review = reviewed!=null;
            var retained = options.Where(o => other.Checked && o.Deep && !Available(o)).ToArray();
            body.AutoScrollPosition = Point.Empty;
            body.SuspendLayout();
            details.SuspendLayout();
            while (details.Controls.Count>0) details.Controls[0].Dispose();
            details.Top = review ? 0 : modes.Height;
            line = 0;
            if (review) Note(modes.Controls.OfType<RadioButton>().Single(r=>r.Checked).Text,true);
            Note(plan.Summary,true);
            Note(plan.Protection);
            if (NeedsConsent() || (!review && other.Checked)) Note("额外清理的文件将永久删除，无法撤销。",true);
            line += Px(6);
            if (review || other.Checked) {
                Choices(retained);
            } else if (reinstall.Checked) {
                Option(rebuild,false);
            } else if (!reinstall.Enabled) {
                Note("无法为重新安装做准备　"+(rebuild==null ? "当前安装不支持重建环境。" : rebuild.Unavailable));
            }
            Note("应用文件   ·   "+plan.ApplicationCount+" 个   ·   "+MaintenanceReport.Size(plan.ApplicationBytes),true);
            PathLine("root","安装目录",plan.Root);
            PathLine("state","本机状态",plan.State);
            PathLine("projects","项目目录",plan.Projects);
            if (plan.PreservedCount>0) {
                Note("另行保留 "+plan.PreservedCount+" 个文件。",true);
                if (review) PathLine("preserved","保留清单",String.Join(Environment.NewLine,plan.Preserved ?? new string[0]),true);
            }
            Note("Windows 会暂存维护工具，不计入空间估算。");
            ProtectedItems(retained);
            details.Height = line;
            body.AutoScrollMinSize = new Size(0,details.Bottom);
            details.ResumeLayout();
            body.ResumeLayout();
            Estimate();
        }
    }
}
