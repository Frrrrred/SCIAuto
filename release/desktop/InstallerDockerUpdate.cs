using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Windows.Forms;

internal static partial class Setup {
    // Deploy's staging hook runs synchronously inside the per-user setup lock.
    static DockerInstall dockerTransaction;

    static int InstallDockerUpdate(string prior,string desktop,Action verify) {
        Application.EnableVisualStyles();
        var update=new DockerInstall(prior,desktop);
        int result=MaintenanceCenter.Wait("正在更新 Docker 工作台并验证原有数据卷…\n构建镜像可能需要一些时间，请勿关闭 Docker。",
            ()=>Locked(()=>{
                bool created;
                using (var gate=new EventWaitHandle(false,EventResetMode.ManualReset,Desktop.UpdateEvent,out created)) {
                    if (!created) return 1618;
                    dockerTransaction=update;
                    try { return update.Install(verify); }
                    finally { dockerTransaction=null; gate.Set(); }
                }
            }));
        if (result==1618) update.notice="另一个维护操作正在进行。本次未写入更新，请稍后重新打开 SCIAuto。";
        if (update.notice!=null)
            MessageBox.Show(update.notice,"SCIAuto",MessageBoxButtons.OK,MessageBoxIcon.Warning);
        return result;
    }

    sealed class DockerInstall {
        readonly string installed=Path.Combine(InstallDirectory,"SCIAuto.exe");
        readonly string prior,desktop;
        Desktop.DockerUpdate runtime;
        DockerUpdateSnapshot snapshot;
        string expected;
        bool pinned,stopRequested,checking,stoppedCandidate;
        internal string notice;

        internal DockerInstall(string prior,string desktop) { this.prior=prior; this.desktop=desktop; }

        internal void Stage(string stage) {
            if (!pinned || !stopRequested) throw new IOException("更新交接不完整。");
            snapshot.CheckOriginal();
            expected=Desktop.CheckDockerPackage(stage,InstallDirectory);
        }

        // --check can legitimately be building images for many minutes. Never
        // replace a live child executable or race a still-running Docker writer.
        void Child(string command) {
            string id=Guid.NewGuid().ToString("N");
            var info=new ProcessStartInfo(installed,command) {
                WorkingDirectory=InstallDirectory,UseShellExecute=false,CreateNoWindow=true
            };
            runtime.SetEndpoint(info);
            info.EnvironmentVariables[Desktop.ChildVariable]=id;
            using (var ready=new EventWaitHandle(false,EventResetMode.ManualReset,Desktop.Signal(id)))
            using (var child=Process.Start(info)) {
                if (child==null) throw new IOException("工作台进程未启动。");
                if (command.Length!=0) {
                    child.WaitForExit();
                    if (child.ExitCode!=0) throw new IOException("工作台服务检查未通过。");
                    return;
                }
                // Only this newly spawned, input-locked WebView is eligible for cancellation.
                var watch=Stopwatch.StartNew();
                while (!child.HasExited && watch.Elapsed.TotalSeconds<120)
                    if (ready.WaitOne(150) && !child.HasExited) return;
                if (!child.HasExited) {
                    try { child.Kill(); } catch (InvalidOperationException) { }
                    child.WaitForExit();
                }
                throw new IOException("未确认新版工作台窗口已加载。");
            }
        }

        void VerifyReady(string commit) {
            snapshot.CheckVolumes();
            if (!UpdateIdentity.IsDocker(DesktopStateDirectory) ||
                UpdateIdentity.Check(InstallDirectory,DesktopStateDirectory)!=commit)
                throw new IOException("无法确认更新后的工作台版本。");
            runtime.Inspect(false);
        }

        void Accept(Action release) {
            if (String.IsNullOrEmpty(expected) || !InstallRepair.SameRelease() || !CanResume())
                throw new IOException("应用安装核对未通过。");
            snapshot.CheckOriginal();
            release();
            checking=true;
            try {
                Child("--check");
                VerifyReady(expected);
                Child("");
            } catch {
                // Stop the partial deployment before the registration and files unwind.
                try { Child("--stop"); stoppedCandidate=true; } catch (Exception) { }
                throw;
            }
        }

        internal int Install(Action verify) {
            try {
                verify();
                runtime=new Desktop.DockerUpdate(InstallDirectory,DesktopStateDirectory);
                snapshot=runtime.Snapshot();
                snapshot.Pin();
                pinned=true;
                verify();
                snapshot.CheckOriginal();
                runtime.Inspect(true,true);
                stopRequested=true;
                Child("--stop");
                verify();
                var guard=UninstallPlan.ForMaintenance(InstallDirectory,DesktopStateDirectory,true);
                guard.RunUntilStartup(()=>CheckDesktopIdle(desktop),release=>{
                    int code=Deploy(new[]{"--quiet"},false,true,desktop,delegate {},null,null,null,false,prior,
                        ()=>Accept(release));
                    if (code!=0) throw new IOException("安装未完成。");
                    return "";
                });
            } catch (Exception) {
                Recover();
                return 1;
            }
            Cleanup();
            return 0;
        }

        void Cleanup() {
            if (!pinned) return;
            snapshot.Complete();
            if (snapshot.Retained) notice=(notice??"工作台已更新。")+
                "\n仍有临时镜像引用或恢复记录，请稍后核对 "+snapshot.Backup;
        }

        void Recover() {
            bool restored=false;
            try {
                if (runtime==null) throw new IOException("Docker 未就绪。");
                runtime.CheckEngine();
                if (!pinned) throw new IOException("未确认原有数据卷。");
                if (checking) {
                    if (!stopRequested || !stoppedCandidate) throw new IOException("未能确认新版已经停止。");
                    snapshot.Restore();
                    // Restore verifies the original settings, images and volumes. Allow
                    // only this old --check to renew its missing pair before VerifyReady.
                    UpdateIdentity.CheckDockerRollback(InstallDirectory,DesktopStateDirectory,prior);
                } else if (!UpdateIdentity.IsDocker(DesktopStateDirectory) ||
                    UpdateIdentity.Check(InstallDirectory,DesktopStateDirectory)!=prior)
                    throw new IOException("无法确认原安装。");
                snapshot.CheckOriginal();
                if (stopRequested) {
                    Child("--check");
                    VerifyReady(prior);
                    snapshot.CheckOriginal();
                } else runtime.Inspect(false);
                Child("");
                restored=true;
            } catch (Exception) {
                notice="未确认工作台恢复，已暂停自动操作。请检查 Docker Desktop、原安装和数据卷，勿重新初始化。"+
                    (pinned ? "\n保留的恢复记录位于 "+snapshot.Backup : "");
            }
            if (!restored) return;
            notice=stopRequested ? "更新未通过验收，已恢复并重新打开原版本。原项目和数据卷已保留。" :
                "未能安全开始更新，已重新打开原版本。请检查正在运行的任务、终端及 Docker 环境。";
            Cleanup();
        }
    }
}
