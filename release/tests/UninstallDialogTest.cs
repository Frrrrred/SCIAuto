using System;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

// No call into the maintenance entry point. The dialog returns a choice only.
internal static class UninstallDialogTest {
    static string output;

    static UninstallPlan Plan() {
        return new UninstallPlan {
            Root = @"C:\Fixture User\本机工作台\SCIAuto", State = @"C:\Fixture User\SCIAuto\state",
            Projects = @"D:\研究项目\Long project " + new string('长', 46), ApplicationBytes = 10485760,
            ApplicationCount = 30, PreservedCount = 2,
            Preserved = new[] { @"runtime\edited.py", @"参考资料\first & second.txt" },
            Summary = "移除当前用户的应用、安装登记及匹配的快捷方式。",
            Protection = "保留科研项目、会话、凭据、备份、Python 与科研环境、Docker 镜像和数据卷。",
            Options = new[] {
                new UninstallOption { Id="rebuild", Title="重装时新建独立 Python 环境",
                                      Description="下次配置时再次确认。保留原项目、端口和旧环境，不复制额外依赖。共用配置的便携版也会收到提示。",
                                      Path=@"C:\Fixture User\SCIAuto\venv" },
                new UninstallOption { Id="cache", Title="清理网页临时缓存",
                                      Description="仅清理可识别的 WebView2 缓存。保留登录信息和站点存储，首次打开可能较慢。", Count=3,
                                      Bytes=2097152, Path=@"C:\Fixture User\SCIAuto\cache" },
                new UninstallOption { Id="logs", Title="诊断日志", Description="删除后将无法追溯历史故障。",
                                      Count=1, Bytes=1024, Path=@"C:\Fixture User\SCIAuto\logs", Unavailable="仍在使用" }
            }
        };
    }

    static void Require(bool pass, string message) {
        if (!pass) throw new Exception(message);
    }

    static Control Find(Form form, string key) {
        return form.Controls.Find(key, true).Single(c => c.Visible);
    }

    static void Click(Form form, string name) {
        ((Button)Find(form,name)).PerformClick();
        Application.DoEvents();
    }

    static void Key(Form form, Keys key) {
        typeof(Form).GetMethod("ProcessDialogKey",BindingFlags.Instance|BindingFlags.NonPublic)
            .Invoke(form,new object[]{key});
        Application.DoEvents();
    }

    static void Capture(Form form, string page) {
        using (var image = new Bitmap(form.Width, form.Height)) {
            form.DrawToBitmap(image, new Rectangle(Point.Empty, form.Size));
            image.Save(Path.Combine(output, page + ".png"), System.Drawing.Imaging.ImageFormat.Png);
        }
    }

    static void Show(Form form) {
        form.ShowInTaskbar=false;
        form.Opacity=0;
        form.Show();
        Application.DoEvents();
    }

    static void CheckDefault() {
        var plan=Plan();
        using (var form = new UninstallDialog.Window(plan,144,new Size(1514,730))) {
            Show(form);
            Require(((RadioButton)Find(form,"modeApp")).Checked,"Default must preserve everything else");
            Require(form.Height<=730 && form.Width<=1514,"Window exceeds the 150% work area");
            Capture(form,"app");
            Click(form,"next");
            Require(Find(form,"confirm").Enabled && !Find(form,"confirm").Focused && form.AcceptButton==null,
                    "Unsafe default confirmation");
            Require(Find(form,"preserved").Text.Contains(plan.Preserved[1]),"Preserved files missing");
            Require(Find(form,"projects").Text==plan.Projects,"Long project path lost");
            Key(form,Keys.Enter);
            Require(form.Visible && form.Selection==null,"Enter confirmed uninstallation");
            Find(form,"confirm").Focus();
            Key(form,Keys.Enter);
            Require(form.Visible && form.Selection==null,"Enter activated the focused destructive button");
            Click(form,"confirm");
            Require(form.Selection!=null && form.Selection.Length==0,"App-only selection lost");
        }
    }

    static void CheckCustom() {
        var plan=Plan();
        using (var form = new UninstallDialog.Window(plan,144,new Size(1514,730))) {
            Show(form);
            ((RadioButton)Find(form,"modeCustom")).Checked=true;
            string before=Find(form,"estimate").Text;
            var cache=(CheckBox)Find(form,"option-cache");
            Require(!cache.Checked && !Find(form,"option-logs").Enabled,"Cleanup enabled by default or despite block");
            cache.Checked=true;
            Require(before!=Find(form,"estimate").Text,"Reclaim estimate did not change");
            Capture(form,"custom");
            Click(form,"next");
            Require(!Find(form,"confirm").Enabled,"Additional cleanup needs an explicit acknowledgement");
            Capture(form,"review");
            ((CheckBox)Find(form,"acknowledge")).Checked=true;
            Click(form,"back");
            Require(form.Selection==null && ((CheckBox)Find(form,"option-cache")).Checked,"Back lost choices or applied them");
            Click(form,"next");
            Require(!Find(form,"confirm").Enabled,"Old approval reused");
            ((CheckBox)Find(form,"acknowledge")).Checked=true;
            Click(form,"confirm");
            Require(form.Selection.SequenceEqual(new[]{"cache"}),"Unexpected extra cleanup");
        }
    }

    static void CheckReinstallAndCancel() {
        var plan=Plan();
        using (var form = new UninstallDialog.Window(plan,96,new Size(1280,680))) {
            Show(form);
            ((RadioButton)Find(form,"modeCustom")).Checked=true;
            ((CheckBox)Find(form,"option-cache")).Checked=true;
            ((RadioButton)Find(form,"modeReinstall")).Checked=true;
            Click(form,"next");
            Click(form,"confirm");
            Require(form.Selection.SequenceEqual(new[]{"rebuild"}),"Reinstall inherited a cleanup option");
        }
        plan.Options[0].Unavailable="无法验证原有环境";
        using (var form = new UninstallDialog.Window(plan,192,new Size(610,430))) {
            Show(form);
            Require(!Find(form,"modeReinstall").Enabled,"Unavailable mode enabled");
            ((RadioButton)Find(form,"modeCustom")).Checked=true;
            Require(!Find(form,"option-rebuild").Enabled,"Disabled option re-enabled");
            Require(form.Height<=430 && form.Width<=610 && ((Panel)Find(form,"body")).VerticalScroll.Visible,
                    "Small display requires scrolling");
            Capture(form,"narrow");
            Click(form,"next");
            Key(form,Keys.Escape);
            Require(form.Selection==null && !form.Visible,"Cancel returned a choice");
        }
        using (var result=UninstallDialog.ResultWindow("已保留修改过的文件。\n未删除被其他程序占用的日志。",true)) {
            Show(result);
            Require(Find(result,"message").Text.Contains("占用") &&
                    ((TextBox)Find(result,"message")).Lines.Length==2 &&
                    Find(result,"message").Text.Contains(Environment.NewLine),"Warning or newline was hidden");
            Capture(result,"warning");
            Click(result,"close");
        }
    }

    static void CheckSmallFileAndScope() {
        var plan=Plan();
        plan.Projects=@"D:\projects\"+new string('x',230);
        plan.Preserved=Enumerable.Range(1,500).Select(n=>plan.Root+@"\file"+n+".txt").ToArray();
        plan.PreservedCount=plan.Preserved.Length;
        plan.Options[2].Unavailable=null;
        using (var form = new UninstallDialog.Window(plan,96,new Size(1366,700))) {
            Show(form);
            ((RadioButton)Find(form,"modeCustom")).Checked=true;
            string before = Find(form,"estimate").Text;
            ((CheckBox)Find(form,"option-logs")).Checked=true;
            Require(before!=Find(form,"estimate").Text,"Small cleanup hidden by rounding");
            Click(form,"next");
            Require(!Find(form,"confirm").Enabled,"Logs need explicit consent");
            Click(form,"back");
            ((RadioButton)Find(form,"modeApp")).Checked=true;
            Click(form,"next");
            var project=(TextBox)Find(form,"projects");
            Require(project.Text==plan.Projects && (project.ScrollBars==ScrollBars.Vertical ||
                    project.Height>=(project.GetLineFromCharIndex(project.Text.Length-1)+1)*project.Font.Height),
                    "Long unbroken directory name is clipped");
            var kept=(TextBox)Find(form,"preserved");
            Require(kept.Lines.Length==plan.PreservedCount && kept.Lines.Last()==plan.Preserved.Last() &&
                    kept.ScrollBars==ScrollBars.Vertical,"Incomplete preservation list");
            Click(form,"confirm");
            Require(form.Selection.Length==0,"Hidden choices carried into app-only mode");
        }
    }

    [STAThread] static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        Application.EnableVisualStyles();
        output=args[0];
        try {
            CheckDefault();
            CheckCustom();
            CheckSmallFileAndScope();
            CheckReinstallAndCancel();
            Console.WriteLine("PASS");
            return 0;
        } catch (Exception error) {
            Console.Error.WriteLine(error);
            return 1;
        }
    }
}
