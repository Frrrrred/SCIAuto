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

    static float Dpi() {
        using (var screen = Graphics.FromHwnd(IntPtr.Zero)) return screen.DpiX;
    }

    static void Style(Form form, int fontSize) {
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

    static Button Action(Form form, string name, string text, bool primary, Rectangle bounds) {
        var button = new InstallWindow.ActionButton(primary) { Name=name, Text=text, Bounds=bounds };
        form.Controls.Add(button);
        return button;
    }

    static TextBox Readout(string name, string value, Rectangle bounds, bool scroll) {
        return new TextBox { Name=name, Multiline=true, Text=value.Replace("\r\n","\n").Replace("\n",Environment.NewLine),
            Bounds=bounds, ReadOnly=true,
            WordWrap=true, BorderStyle=BorderStyle.None, BackColor=Surface, ForeColor=Paper,
            ScrollBars=scroll ? ScrollBars.Vertical : ScrollBars.None, ShortcutsEnabled=true };
    }

    // WinForms draws disabled captions in a dark system color even on a dark window.
    static void UnavailableLabel(ButtonBase button, Graphics graphics, int glyphWidth) {
        int left = glyphWidth+5;
        TextRenderer.DrawText(graphics,button.Text,button.Font,
            new Rectangle(left,0,button.Width-left,button.Height),Muted,
            TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine);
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

    internal static void Completed(string message, bool warning) {
        using (var window = ResultWindow(message,warning)) window.ShowDialog();
    }

    internal static Form ResultWindow(string message, bool warning) {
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
        readonly Button next, back, cancel, confirm;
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
                Bounds=new Rectangle(margin,Px(15),contentWidth,Px(34)) };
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
            heading.Text = review ? "复核卸载范围" : "卸载 SCIAuto";
            modes.Visible = next.Visible = !review;
            back.Visible = confirm.Visible = review;
            acknowledge.Checked = false;
            acknowledge.Visible = NeedsConsent();
            confirm.Enabled = !NeedsConsent();
            body.Height = (NeedsConsent() ? acknowledge.Top : estimate.Top)-body.Top-Px(12);
            Render();
            ActiveControl = review ? (Control)back : modes.Controls.OfType<RadioButton>().Single(r=>r.Checked);
            body.AutoScrollPosition = Point.Empty;
        }

        static string SizeText(long bytes) {
            string[] units = { "B", "KiB", "MiB", "GiB", "TiB" };
            double value = bytes;
            int unit = 0;
            while (unit<units.Length-1 && value>=1024) { unit++; value/=1024; }
            return value.ToString("0.##")+" "+units[unit];
        }

        void Estimate() {
            var items = reviewed ?? Chosen();
            long bytes = plan.ApplicationBytes+items.Sum(o => o.Bytes);
            long count = plan.ApplicationCount+items.Sum(o => (long)o.Count);
            estimate.Text = "预计释放  "+SizeText(bytes)+"   ·   "+count+" 个文件";
        }

        int Measure(string text, int width) {
            return TextRenderer.MeasureText(text,Font,new Size(width,Int32.MaxValue),
                TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix).Height;
        }

        void Note(string text, bool bright=false) {
            if (String.IsNullOrEmpty(text)) return;
            int height = Math.Max(Font.Height,Measure(text,contentWidth-Px(4)))+Px(3);
            details.Controls.Add(new Label { Text=text, ForeColor=bright ? Paper : Muted, UseMnemonic=false,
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
            string title = option.Title+"   ·   "+SizeText(option.Bytes);
            if (option.Count>0) title += "（"+option.Count+" 个文件）";
            if (editable) {
                var check = new OptionButton { Name="option-"+option.Id, Text=title, UseMnemonic=false,
                    Enabled=Available(option), Checked=Available(option) && custom.Contains(option.Id),
                    Bounds=new Rectangle(0,line,contentWidth,Px(26)) };
                check.CheckedChanged += delegate {
                    if (check.Checked && check.Enabled) custom.Add(option.Id);
                    else custom.Remove(option.Id);
                    Estimate();
                };
                details.Controls.Add(check);
                line += Px(28);
            } else Note(title,true);
            Note(Available(option) ? option.Description : "不可选　"+option.Unavailable);
            PathLine("path-"+option.Id,"相关路径",option.Path);
            line += Px(6);
        }

        void Render() {
            bool review = reviewed!=null;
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
            if (review) {
                foreach (var item in reviewed) Option(item,false);
            } else if (other.Checked) {
                foreach (var item in options) Option(item,true);
            } else if (reinstall.Checked) {
                Option(rebuild,false);
            } else if (!reinstall.Enabled) {
                Note("无法为重新安装做准备　"+(rebuild==null ? "当前安装不支持重建环境。" : rebuild.Unavailable));
            }
            Note("应用文件   ·   "+plan.ApplicationCount+" 个   ·   "+SizeText(plan.ApplicationBytes),true);
            PathLine("root","安装目录",plan.Root);
            PathLine("state","本机状态",plan.State);
            PathLine("projects","项目目录",plan.Projects);
            if (plan.PreservedCount>0) {
                Note("另行保留 "+plan.PreservedCount+" 个文件。",true);
                if (review) PathLine("preserved","保留清单",String.Join(Environment.NewLine,plan.Preserved ?? new string[0]),true);
            }
            Note("Windows 会暂存维护工具，不计入空间估算。");
            details.Height = line;
            body.AutoScrollMinSize = new Size(0,details.Bottom);
            details.ResumeLayout();
            body.ResumeLayout();
            Estimate();
        }
    }
}
