using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

internal static partial class OfficialUpdate {
    internal static string CheckAction(string latest,string mode) {
        if (latest=="limited" || latest=="offline" || latest=="invalid") return latest;
        if (Revision(latest)<=Revision(DesktopRevision.Tag)) return "current";
        return mode=="local-python" || mode=="local-docker" ? "available" : "manual";
    }
}

internal static partial class Desktop {
    sealed partial class StudioDesktopWindow {
        internal Func<bool> ReserveUpdate;
        internal Action ReleaseUpdate, FinishUpdate;
        bool updateLocked;
        internal bool UpdateLocked { get { return updateLocked; } }

        async Task ConfirmUpdateWindow(Uri origin,int page) {
            // The installer keeps the previous program until the actual shell has mounted.
            try {
                for (int i=0;i<100 && UpdateChild!=null && CurrentDocument(origin,page);i++) {
                    if (await BrowserAllows("!!document.querySelector('[data-release-badge-trigger=true]')") &&
                        CurrentDocument(origin,page) && UpdateChild!=null) {
                        await Task.Run((Action)ConfirmRunningDocker);
                        if (!CurrentDocument(origin,page) || UpdateChild==null) return;
                        using (var ready=EventWaitHandle.OpenExisting(Signal(UpdateChild))) ready.Set();
                        UpdateChild=null;
                        webView.Enabled=true;
                        return;
                    }
                    await Task.Delay(250);
                }
            } catch (Exception ex) { LogStartup("Update window: "+ex.GetType().Name); }
        }

        void QueueDesktopUpdate(string request) {
            if (selfTestMode || currentBaseUrl==null || (!exitOnUserClose && FinishUpdate==null)) {
                ResolveBridgePromise(request,"unavailable");
                return;
            }
            if (checkingExit || environmentPending || updateLocked || (ReserveUpdate!=null && !ReserveUpdate())) {
                ResolveBridgePromise(request,"busy");
                return;
            }
            environmentPending=true;
            int page=documentGeneration;
            Uri origin=currentBaseUrl;
            BeginInvoke((Action)(async ()=>{
                string receipt="error";
                try {
                    if (CanUpdate(origin,page) && await BrowserAllows("window.__sciautoTakeUpdateClick()"))
                        receipt=await UpdateDesktop(origin,page);
                } catch (Exception ex) {
                    LogStartup("Update stopped: "+ex.GetType().Name);
                } finally {
                    environmentPending=false;
                    if (ReleaseUpdate!=null) ReleaseUpdate();
                    if (!IsDisposed && !Disposing && documentGeneration==page)
                        ResolveBridgePromise(request,receipt);
                }
            }));
        }

        bool CanUpdate(Uri origin,int page) {
            return Visible && !checkingExit && CurrentDocument(origin,page);
        }

        async Task<bool> BrowserAllows(string script) {
            var check=webView.CoreWebView2.ExecuteScriptAsync(script);
            return await Task.WhenAny(check,Task.Delay(2500))==check && await check=="true";
        }

        async Task<bool> DraftsClear(Uri origin,int page) {
            if (!CanUpdate(origin,page)) return false;
            const string script=@"(() => {
                const ready = new Event('sciauto-draft-guard');
                window.dispatchEvent(ready);
                return ready.present === true &&
                    window.dispatchEvent(new Event('sciauto-check-drafts',{cancelable:true})) &&
                    window.dispatchEvent(new Event('beforeunload',{cancelable:true}));
            })()";
            return await BrowserAllows(script) && CanUpdate(origin,page);
        }

        static string IdleUpdate(string operation) {
            var profile=ReadJson(Path.Combine(stateDir,"setup-profile.json"));
            return RunPythonSetup(ConfiguredPython(profile,"无法核实当前运行环境"),operation,"请先保存工作并结束活动任务和终端。");
        }

        async Task RecoverUpdate(string previous,Uri origin,int page) {
            try {
                var resume=Task.Run(()=>{
                    if (UpdateIdentity.Check(root,stateDir)!=previous) return null;
                    var data=new System.Web.Script.Serialization.JavaScriptSerializer()
                        .Deserialize<System.Collections.Generic.Dictionary<string,object>>(IdleUpdate("check-stop-for-update"));
                    if (!Equals(data["idle"],true) || !Equals(data["running"],false)) return null;
                    return EnsureBackendReady();
                });
                if (await Task.WhenAny(resume,Task.Delay(35000))==resume && await resume!=null &&
                    await DraftsClear(origin,page)) ShowAndNavigate(await resume,"/",false);
            } catch (Exception ex) { LogStartup("Update recovery: "+ex.GetType().Name); }
        }

        async Task Progress(Uri origin,int page,string phase) {
            if (!CanUpdate(origin,page)) return;
            await BrowserAllows("window.dispatchEvent(new CustomEvent('sciauto-update-progress',{detail:'"+phase+"'}))");
        }

        static void ConfirmRunningDocker() {
            using (AcquireLocalServiceLock(0)) {
                UpdateIdentity.Check(root,stateDir);
                var runtime=new DockerUpdate(root,stateDir);
                if (previousMounts!=runtime.mounts) throw new IOException("数据卷发生变化。");
                runtime.Inspect(false);
                CheckImageInputs();
            }
        }

        static void CheckImageInputs() {
            var profile=ReadDockerProfile(Path.Combine(stateDir,"setup-profile.json"));
            string bin=FindDocker(true), endpoint=VerifyLocalDockerEngine(bin);
            if (DockerBuildPlan(profile,ReadJson(Path.Combine(root,"components.json")),NormalizeRoles(null,profile),
                    tag=>DockerLabels(bin,endpoint,tag)).Count!=0)
                throw new IOException("当前镜像与已安装的组件清单不一致。");
        }

        static void CheckDockerIdle() {
            using (AcquireLocalServiceLock(0)) {
                var profile=ReadDockerProfile(Path.Combine(stateDir,"setup-profile.json"));
                var expected=BuildLocalComposeObject(NormalizeRoles(null,profile),(string)profile["version"],
                    SavedPort(profile),null,(string)profile["hostPairDir"]);
                if (!SameCompose(ReadJson(Path.Combine(stateDir,"compose.active.json")),expected))
                    throw new IOException("当前 Compose 配置与内置模板不匹配。");
                CheckImageInputs();
                new DockerUpdate(root,stateDir).Inspect(true);
            }
        }

        async Task<string> UpdateDesktop(Uri origin,int page) {
            var status=await Task.Run(()=>{
                var profile=ReadJson(Path.Combine(stateDir,"setup-profile.json"));
                return OfficialUpdate.CheckAction(OfficialUpdate.CheckLatest(),SavedMode(profile));
            });
            if (!CanUpdate(origin,page)) return "cancelled";
            if (status!="available") return status;
            if (!await DraftsClear(origin,page)) return "unsaved";
            string previous;
            bool docker;
            try {
                previous=await Task.Run(()=>UpdateIdentity.Check(root,stateDir));
                docker=UpdateIdentity.IsDocker(stateDir);
            }
            catch (IOException) { return "unavailable"; }
            try {
                if (docker) await Task.Run((Action)CheckDockerIdle);
                else await Task.Run(()=>IdleUpdate("check-stop-for-update"));
            }
            catch (Exception) { return "busy"; }
            if (!CanUpdate(origin,page)) return "cancelled";
            await Progress(origin,page,"download");
            using (var media=await Task.Run(()=>OfficialUpdate.Fetch())) {
                if (media==null) return "current";
                await Progress(origin,page,"prepare");
                if (!await DraftsClear(origin,page)) return "unsaved";
                using (var handoff=new UpdateHandoff()) {
                    await Task.Run(()=>handoff.Prepare(media.Path,media.Tag,DesktopRevision.Tag,previous));
                    if (!CanUpdate(origin,page)) return "cancelled";
                    updateLocked=true;
                    webView.Enabled=false;
                    try {
                        if (previous!=await Task.Run(()=>UpdateIdentity.Check(root,stateDir)) ||
                            docker!=UpdateIdentity.IsDocker(stateDir)) return "unavailable";
                        if (docker) {
                            try { await Task.Run((Action)CheckDockerIdle); }
                            catch (Exception) { return "busy"; }
                        }
                        await Progress(origin,page,"restart");
                        if (!handoff.Ready || !await DraftsClear(origin,page)) return "unsaved";
                        bool stopped=false,committed=false;
                        try {
                            // The installer must pin the running images before stopping Docker.
                            if (!docker) {
                                await Task.Run(()=>IdleUpdate("stop-for-update"));
                                stopped=true;
                            }
                            handoff.Commit();
                            committed=true;
                        } catch (Exception ex) { LogStartup("Update handoff: "+ex.GetType().Name); }
                        if (!committed) {
                            if (!docker) await RecoverUpdate(previous,origin,page);
                            return stopped ? "error" : "busy";
                        }
                        media.Launched();
                        AllowPermanentClose=true;
                        if (FinishUpdate!=null) FinishUpdate();
                        else Close();
                        return "updated";
                    } finally {
                        if (!AllowPermanentClose && !IsDisposed && !Disposing) {
                            updateLocked=false;
                            webView.Enabled=true;
                        }
                    }
                }
            }
        }
    }
}
