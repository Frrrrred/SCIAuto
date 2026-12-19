using System;
using System.Net;
using System.Windows.Forms;

// Standalone read-only check for already installed clients. It never initiates an installation.
internal static partial class OfficialUpdate {
    static string StatusText(string result) {
        switch(result) {
            case "limited": return "GitHub 暂时限制了更新检查。请稍后再试。";
            case "invalid": return "发布信息未通过核验，已停止检查。";
            case "offline": return "暂时无法获取官方发布信息，请检查网络或 GitHub CLI 的登录状态。";
            default: return "Windows 最新正式版  " + result + "\n\n已核验官方仓库、发布版本及五项附件的元数据。";
        }
    }

    [STAThread]
    public static int Main(string[] args) {
        bool probe=args.Length==1 && args[0]=="--cli-only";
        if (args.Length!=0 && !probe) return 2;
        // In the transport probe, refuse the anonymous fallback so success proves gh worked.
        string result=probe ? Checks.Check(url=>{ throw new WebException(); }) : CheckLatest();
        bool verified=result.StartsWith("v",StringComparison.Ordinal);
        if (probe) Console.WriteLine(result);
        else MessageBox.Show(StatusText(result),"SCIAuto · 检查更新",MessageBoxButtons.OK,
            verified ? MessageBoxIcon.Information : MessageBoxIcon.Warning);
        return verified ? 0 : 1;
    }
}
