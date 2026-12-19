using System;
using System.Drawing;
using System.Linq;
using System.Text;
using System.Windows.Forms;

// The installation media provides the evidence, never the damaged installation.
internal static class RepairDialog {
    internal static Form Window(string title,string detail,bool allow) {
        var form=new Form();
        var area=Screen.FromPoint(Cursor.Position).WorkingArea;
        float scale=Math.Max(1,Math.Min(UninstallDialog.Dpi()/96f,
            Math.Min((area.Width-32)/570f,(area.Height-70)/362f)));
        Func<int,int> p=x=>(int)Math.Round(x*scale);
        UninstallDialog.Style(form,p(13));
        form.Text="SCIAuto · 安装修复";
        form.AutoScroll=true;
        form.ClientSize=new Size(Math.Min(p(570),area.Width-28),Math.Min(p(362),area.Height-68));
        form.Controls.Add(new Label { Text=title,Bounds=new Rectangle(p(20),p(16),p(525),p(32)),
            Font=new Font(form.Font.FontFamily,p(18),FontStyle.Bold,GraphicsUnit.Pixel) });
        form.Controls.Add(UninstallDialog.Readout("details",detail,new Rectangle(p(20),p(58),p(528),p(226)),true));
        var close=UninstallDialog.Action(form,"close",allow?"取消":"关闭",false,
            new Rectangle(p(allow ? 308 : 438),p(306),p(110),p(36)));
        close.DialogResult=DialogResult.Cancel;
        form.CancelButton=close;
        if (allow) {
            var confirm=UninstallDialog.Action(form,"repair","确认修复",true,
                new Rectangle(p(426),p(306),p(122),p(36)));
            confirm.DialogResult=DialogResult.OK;
        }
        form.ActiveControl=close;
        return form;
    }

    internal static string Details(InstallRepair plan,bool links) {
        var text=new StringBuilder(plan.Summary).AppendLine();
        if (plan.EnvironmentMissing) text.AppendLine("请从可信原件恢复 desktop.env 后再复查。修复不会代填本机配置。");
        text.AppendLine(links ? "快捷方式已匹配。" : "快捷方式不完整或有冲突。仅在应用完整时补回缺失的快捷方式，冲突项保留。");
        if (plan.CanRepair) text.AppendLine("\n待补回\n"+String.Join("\n",plan.Missing));
        if (plan.Changed.Length>0) text.AppendLine("\n内容不同，保留原件\n"+String.Join("\n",plan.Changed));
        if (plan.Preserved.Length>0) text.AppendLine("\n本机配置或无法核验，原样保留\n"+String.Join("\n",plan.Preserved));
        if (plan.Changed.Length>0 || plan.Preserved.Any(p=>p!="desktop.env"))
            text.AppendLine("\n请关闭占用程序并核对变更。确认需要保留的文件后，移到安装目录之外，再用同版安装包复查。");
        return text.ToString();
    }

    internal static bool Show(IWin32Window owner,string title,string text,bool allow=false) {
        using (var form=Window(title,text,allow)) return form.ShowDialog(owner)==DialogResult.OK;
    }
}
