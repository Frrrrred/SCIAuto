using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Windows.Forms;

internal static partial class Setup {
    // Check the extracted candidate against the previous files and environment
    // while the old registration and every installed byte are still intact.
    static void CheckStagedUpgrade(string stage) {
        if (UpdateIdentity.IsDocker(DesktopStateDirectory)) {
            if (dockerTransaction==null) throw new IOException("未确认 Docker 更新交接。");
            dockerTransaction.Stage(stage);
            return;
        }
        string python=UpdateIdentity.Interpreter(DesktopStateDirectory);
        string[] args={"-IB","-X","utf8",Path.Combine(stage,"local_setup.py"),"preflight-upgrade",
            "--runtime",stage,"--state",DesktopStateDirectory,"--current-runtime",InstallDirectory};
        using (var probe=Process.Start(new ProcessStartInfo(python,String.Join(" ",args.Select(Quote))) {
            UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=stage
        })) {
            if (probe==null || !probe.WaitForExit(90000) || probe.ExitCode!=0)
                throw new IOException("升级预检未通过，原版已保留。请核对运行环境、任务和可用空间。");
        }
    }

    static int AcceptDesktopUpdate(string[] args) {
        if (!UpdateHandoff.Valid(args,DesktopRevision.Tag) ||
            typeof(Setup).Assembly.GetManifestResourceInfo("SCIAuto.maintenance")==null) return 1;
        string installed=Path.Combine(InstallDirectory,"SCIAuto.exe");
        string prior=args[3];
        bool accepted=false,docker=false;
        try {
            string desktop=GetCurrentDesktopName();
            Action verify=()=>{
                if (!UserRegistration.Registered || MsiInstalled() || InstallRepair.SameRelease() ||
                    UpdateIdentity.Check(InstallDirectory, DesktopStateDirectory)!=prior)
                    throw new IOException("原安装与更新源不匹配。");
            };
            if (!UpdateHandoff.Receive(args,DesktopRevision.Tag,installed,verify)) return 1;
            accepted=true;
            docker=UpdateIdentity.IsDocker(DesktopStateDirectory);
            if (docker) return InstallDockerUpdate(prior,desktop,verify);
            int result=Locked(()=>{
                verify();
                var guard=UninstallPlan.ForMaintenance(InstallDirectory,DesktopStateDirectory,true);
                guard.RunWhileIdle(()=>CheckDesktopIdle(desktop),()=>{
                    var code=Deploy(new[]{"--quiet"},false,true,desktop,delegate {},null,null,null,false,prior);
                    if (code!=0 || !InstallRepair.SameRelease() || !CanResume())
                        throw new IOException("未能确认新版安装文件。");
                    return "";
                });
                // First start reconciles the existing profile and runs the normal upgrade preflight.
                using (var check=Process.Start(new ProcessStartInfo(installed,"--check") {
                    WorkingDirectory=InstallDirectory,UseShellExecute=false,CreateNoWindow=true
                })) {
                    if (check==null || !check.WaitForExit(240000) || check.ExitCode!=0)
                        throw new IOException("新版启动检查未通过，请打开工作台核对运行环境。");
                }
                if (UpdateIdentity.Check(InstallDirectory,DesktopStateDirectory)==prior)
                    throw new IOException("无法确认新版本生效。");
                using (var app=Process.Start(new ProcessStartInfo(installed) {
                    WorkingDirectory=InstallDirectory,UseShellExecute=true
                })) {
                    if (app==null) throw new IOException("请从开始菜单重新打开 SCIAuto。");
                }
                return 0;
            });
            if (result!=0) throw new IOException("另一个安装正在进行。");
            return 0;
        } catch (Exception ex) {
            if (docker) {
                MessageBox.Show("Docker 更新未完成。请保留现有安装和数据卷，并检查 Docker Desktop 状态。","SCIAuto",
                    MessageBoxButtons.OK,MessageBoxIcon.Warning);
                return 1;
            }
            if (accepted || ex is TimeoutException)
                MessageBox.Show("更新未完成。请从开始菜单重新打开 SCIAuto，核对安装和运行环境。\n"+ex.Message,
                    "SCIAuto",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return 1;
        }
    }
}
