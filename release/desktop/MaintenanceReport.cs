using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Windows.Forms;

internal static class MaintenanceReport {
    internal static string Size(long bytes) {
        if (bytes<0) return "未统计";
        string[] units = { "B", "KiB", "MiB", "GiB", "TiB" };
        double value = bytes;
        int unit = 0;
        while (unit<units.Length-1 && value>=1024) { unit++; value/=1024; }
        return value.ToString("0.##")+" "+units[unit];
    }

    static string Category(UninstallOption item) {
        if (item.Id.StartsWith("venv-")) return "独立 Python 环境";
        return item.Title;
    }

    internal static string Text(UninstallPlan plan,string[] selected) {
        var output=new StringBuilder();
        bool done=selected!=null;
        output.AppendLine(done ? "SCIAuto · 卸载结果" : "SCIAuto · 空间预览（尚未执行）");
        output.AppendLine("生成时间  "+DateTimeOffset.Now.ToString("yyyy-MM-dd HH:mm:ss zzz"));
        output.AppendLine("清单匹配的应用文件  "+plan.ApplicationCount+" 个，"+Size(plan.ApplicationBytes));
        output.AppendLine("保留的已修改应用文件  "+plan.PreservedCount+" 个");
        foreach (var item in plan.Options) {
            bool blocked=!String.IsNullOrEmpty(item.Unavailable);
            if (blocked && !item.Deep) continue;
            string action=blocked ? "保护" : !done ? "可选" : selected.Contains(item.Id) ? "已选择" : "未选择";
            string size=item.Id=="rebuild" ? "" : "  "+Size(blocked ? item.RetainedBytes : item.Bytes);
            output.AppendLine(action+"  "+Category(item)+size);
        }
        if (done) {
            output.AppendLine("已清理  "+plan.RemovedCount+" 个文件，共 "+Size(plan.RemovedBytes));
            output.AppendLine("需要核对的残留位置  "+plan.Leftovers.Distinct().Count()+" 处");
        }
        output.AppendLine("按文件逻辑大小统计。临时维护程序、磁盘分配差异及未检查的内容不计入释放量。");
        output.AppendLine("工程、会话、当前环境、用户配置、外部凭据与 Docker 资源均不属于清理目标。");
        return output.ToString();
    }

    internal static void SaveNew(UninstallPlan plan,string[] selected,string path) {
        path=Path.GetFullPath(path);
        MaintenanceCenter.GuardDestination(plan,path);
        if (!String.Equals(Path.GetExtension(path),".txt",StringComparison.OrdinalIgnoreCase) ||
            path.IndexOf(':',2)>=0 || new[]{plan.Root,plan.State,plan.Projects}.Any(root=>
                !String.IsNullOrEmpty(root) && path.StartsWith(root.TrimEnd('\\')+"\\",StringComparison.OrdinalIgnoreCase)))
            throw new IOException("请选择程序、状态和工程目录之外的新文本文件。");
        var data=new UTF8Encoding(false).GetBytes(Text(plan,selected));
        using (var file=new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.None)) {
            file.Write(data,0,data.Length);
            file.Flush(true);
        }
    }

    internal static void Save(IWin32Window owner, UninstallPlan plan,string[] selected) {
        using (var dialog=new SaveFileDialog { Filter="文本报告 (*.txt)|*.txt", RestoreDirectory=true,
                InitialDirectory=MaintenanceCenter.UserFolder(),
                FileName="SCIAuto-"+(selected==null ? "空间预览-" : "卸载结果-")+DateTime.Now.ToString("yyyyMMdd-HHmmss")+".txt",
                Title="保存报告（不含文件路径或会话内容）" }) {
            if (dialog.ShowDialog(owner)!=DialogResult.OK) return;
            try {
                SaveNew(plan,selected,dialog.FileName);
                MessageBox.Show(owner,"报告已保存。","SCIAuto");
            } catch (Exception ex) {
                MessageBox.Show(owner,"保存失败。请选择有写入权限的新文件名。\n"+ex.Message,"SCIAuto");
            }
        }
    }
}
