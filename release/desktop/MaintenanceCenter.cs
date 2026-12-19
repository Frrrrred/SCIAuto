using System;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

// An owner-bound backup and an explicit handoff have separate tabs, paths
// and receipts. Neither operation grants rights over the original project.
internal static class MaintenanceCenter {
    internal static T Wait<T>(string message, Func<T> operation) {
        using (var form=new Form()) {
            float scale=Math.Max(1,UninstallDialog.Dpi()/96f);
            UninstallDialog.Style(form,(int)(13*scale));
            form.Text="SCIAuto";
            form.ControlBox=false;
            form.ClientSize=new Size((int)(430*scale),(int)(96*scale));
            form.Controls.Add(new Label { Text=message, Dock=DockStyle.Fill, TextAlign=ContentAlignment.MiddleCenter });
            Exception failure=null;
            T result=default(T);
            bool running=true;
            form.FormClosing+=(s,e)=>e.Cancel=running;
            form.Shown+=delegate {
                var worker=new Thread(delegate() {
                    try { result=operation(); }
                    catch (Exception error) { failure=error; }
                    form.BeginInvoke(new Action(()=>{running=false;form.Close();}));
                });
                // The registration commit uses the Windows Shell shortcut COM object.
                worker.SetApartmentState(ApartmentState.STA);
                worker.Start();
            };
            form.ShowDialog();
            if (failure!=null) throw failure;
            return result;
        }
    }

    internal static string UserFolder() {
        // Apps & Features may start the maintenance process in System32.
        string docs=Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
        return !String.IsNullOrEmpty(docs) && !docs.StartsWith(@"\\") && Directory.Exists(docs)
            ? docs : Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
    }

    internal static void GuardDestination(UninstallPlan plan,string path) {
        if (String.IsNullOrWhiteSpace(path) || !Path.IsPathRooted(path) || path.StartsWith(@"\\"))
            throw new IOException("请选择本机完整路径。");
        string full=Path.GetFullPath(path);
        UninstallPlan.CheckDirectory(Path.GetDirectoryName(full));
        var parent=new DirectoryInfo(Path.GetDirectoryName(full));
        for (;parent!=null;parent=parent.Parent) {
            if ((File.Exists(Path.Combine(parent.FullName,"manifest.json")) && Directory.Exists(Path.Combine(parent.FullName,"payload"))) ||
                Directory.Exists(Path.Combine(parent.FullName,".sciauto")) || File.Exists(Path.Combine(parent.FullName,"pyvenv.cfg")))
                throw new IOException("请勿写入已有工程、快照或 Python 环境。");
        }
        string storage=Path.GetDirectoryName(plan.State);
        foreach (string protectedRoot in new[]{Environment.GetFolderPath(Environment.SpecialFolder.Windows),
                    plan.State,plan.Root,Path.Combine(storage,"packages"),
                    Path.Combine(storage,"tools"), Path.Combine(storage,"venv"),plan.ActiveEnvironment}) {
            if (String.IsNullOrWhiteSpace(protectedRoot)) continue;
            if ((full.TrimEnd('\\')+"\\").StartsWith(protectedRoot.TrimEnd('\\')+"\\",StringComparison.OrdinalIgnoreCase))
                throw new IOException("请选择 Windows、程序、环境和维护目录之外的新位置。");
        }
    }

    internal static string Summary(UninstallPlan plan) {
        var list=new StringBuilder();
        list.AppendLine("应用文件    "+MaintenanceReport.Size(plan.ApplicationBytes)+"    ·    "+plan.ApplicationCount+" 个");
        list.AppendLine("安装目录    "+plan.Root);
        list.AppendLine("状态目录    "+plan.State);
        list.AppendLine("工程目录    "+plan.Projects);
        list.AppendLine();
        foreach (var item in plan.Options.Where(o=>o.Id!="rebuild")) {
            bool retained=!String.IsNullOrEmpty(item.Unavailable);
            string title=item.Title;
            if (title.StartsWith("保留",StringComparison.Ordinal) || title.StartsWith("清理",StringComparison.Ordinal))
                title=title.Substring(2);
            list.AppendLine((retained ? "保留    " : "可选    ")+title+"    "+
                (retained && !item.Deep ? "" : MaintenanceReport.Size(retained ? item.RetainedBytes : item.Bytes)));
            if (retained) list.AppendLine("    "+item.Unavailable);
        }
        list.AppendLine();
        list.AppendLine("可选项仅在卸载助手的「自定义卸载」中勾选后清理。容量按文件大小估算。");
        list.AppendLine("当前环境、项目、会话和账户资料保留。Docker 资源可能与其他安装共用，不连接引擎，也不计入可回收容量。");
        list.AppendLine("迁移前可在工作台「设置 → 环境管理」导出偏好。共享图像凭据须在图像工作区单独处理。");
        list.AppendLine();
        list.Append(LegacyInventory.Summary(plan));
        return list.ToString();
    }

    internal static void Open(IWin32Window owner,UninstallPlan plan,Action ready) {
        using (var form=new Window(plan,ready)) form.ShowDialog(owner);
    }

    internal sealed class Window : Form {
        readonly string[] keys={"space","inspect","backup","verify","restore","export","check-transfer","import"};
        readonly string[] titles={"空间明细","检查工程","备份工程","验证快照","恢复工程","导出交接包","核验交接包","接收工程"};
        readonly Button[] tabs;
        readonly Label[] names=new Label[3];
        readonly TextBox[] boxes=new TextBox[3];
        readonly Button[] choose=new Button[3];
        readonly TextBox summary,info,status;
        readonly CheckBox consent;
        readonly Button run,close,report,handoff;
        readonly UninstallPlan plan;
        readonly Action ready;
        readonly float scale;
        int mode;
        bool Exporting { get { return mode==2 || mode==5; } }
        bool Writes { get { return Exporting || mode==4 || mode==7; } }
        static int SourceType(int page) { return page<3 ? 0 : page<5 ? 1 : page==5 ? 2 : 3; }
        bool busy;
        int P(int x) {return (int)Math.Round(x*scale);}
        Rectangle Box(int x,int y,int w,int h) {return new Rectangle(P(x),P(y),P(w),P(h));}

        internal Window(UninstallPlan plan, Action ready) {
            this.plan=plan; this.ready=ready;
            var room=Screen.FromPoint(Cursor.Position).WorkingArea;
            scale=Math.Max(1,Math.Min(UninstallDialog.Dpi()/96f,Math.Min((room.Width-28)/658f,(room.Height-70)/470f)));
            UninstallDialog.Style(this,P(13));
            Text="SCIAuto · 迁移与空间";
            ClientSize=new Size(Math.Min(room.Width-24,P(658)),Math.Min(room.Height-66,P(470)));
            AutoScroll=true;
            Controls.Add(new Label { Text="迁移与空间", Font=new Font(Font.FontFamily,P(20),FontStyle.Bold,GraphicsUnit.Pixel),
                Bounds=Box(21,14,360,33) });
            handoff=UninstallDialog.Action(this,"handoff","跨用户交接",false,Box(498,10,138,32));
            handoff.Click+=delegate { Switch(mode<5 ? 5 : 0); };
            tabs=new Button[keys.Length];
            for (int i=0;i<keys.Length;i++) {
                int index=i;
                tabs[i]=UninstallDialog.Action(this,keys[i],titles[i],false,Box(21+(i%5)*125,54,115,32));
                tabs[i].Click+=delegate { Switch(index); };
            }
            summary=UninstallDialog.Readout("inventory",Summary(plan),Box(21,101,615,292),true);
            info=UninstallDialog.Readout("notice","",Box(21,101,615,68),true);
            status=UninstallDialog.Readout("status","",Box(21,350,615,48),true);
            for (int i=0;i<3;i++) {
                int index=i;
                int top=183+i*42;
                names[i]=new Label {Bounds=Box(21,top+4,86,27)};
                boxes[i]=new TextBox {Name=new[]{"source","target","receipt"}[i],Bounds=Box(111,top+3,432,29),
                    BackColor=Color.FromArgb(33,33,33),ForeColor=ForeColor,BorderStyle=BorderStyle.FixedSingle};
                choose[i]=UninstallDialog.Action(this,"choose"+i,"选择…",false,Box(553,top,83,30));
                choose[i].Click+=delegate { Browse(index); };
                boxes[i].TextChanged+=delegate { if (!busy) {consent.Checked=false;status.Clear();RefreshRun();} };
                Controls.AddRange(new Control[]{names[i],boxes[i]});
            }
            consent=new CheckBox {Name="consent",Bounds=Box(21,308,615,35)};
            consent.CheckedChanged+=delegate { RefreshRun(); };
            Controls.AddRange(new Control[]{summary,info,status,consent});
            report=UninstallDialog.Action(this,"preview","保存空间报告",false,Box(21,416,138,34));
            report.Click+=delegate { MaintenanceReport.Save(this,plan,null); };
            run=UninstallDialog.Action(this,"run","开始检查",true,Box(508,416,128,34));
            run.Click+=async delegate {await Execute();};
            close=UninstallDialog.Action(this,"close","关闭",false,Box(395,416,100,34));
            close.Click+=delegate {Close();};
            CancelButton=close;
            FormClosing+=(s,e)=>e.Cancel=busy;
            Switch(0);
        }

        void Switch(int next) {
            if (busy) return;
            bool reset=SourceType(mode)!=SourceType(next);
            mode=next;
            handoff.Text=mode<5 ? "跨用户交接" : "返回本机备份";
            for (int i=0;i<tabs.Length;i++) {
                tabs[i].Visible=(mode<5)==(i<5);
                tabs[i].Enabled=i!=mode;
            }
            summary.Visible=report.Visible=mode==0;
            info.Visible=run.Visible=status.Visible=mode!=0;
            consent.Visible=Writes;
            consent.Checked=false;
            consent.Text=mode==5 ? "已停止任务并检查隐私，允许接收方取得文件与问答的未加密副本" :
                mode==7 ? "已独立确认来源可信，同意在当前账户创建新工程，不继承原账户权限" :
                mode==2 ? "已停止工程任务，确认保存含会话及原始文件的未加密副本" :
                "已确认回执来源可信，同意创建新工程并重新绑定工程身份";
            names[0].Text=mode>=6 ? "交接包目录" : mode<3 || mode==5 ? "原工程" : "快照目录";
            names[1].Text=mode==5 ? "新交接目录" : mode==2 ? "新快照目录" : "新工程目录";
            names[2].Text="独立回执";
            for (int i=0;i<3;i++) {
                bool show=mode>0 && (i==0 || (i==1 ? Writes : mode!=1));
                names[i].Visible=boxes[i].Visible=choose[i].Visible=show;
                boxes[i].AccessibleName=names[i].Text;
                if (reset || i==1) boxes[i].Clear();
            }
            info.Text=new[]{"","适用于已停止任务的单用户本机工程。选择含 .sciauto 的工程目录，检查所有者、会话和文件完整性。复杂会话、共享授权或盲法数据可能无法迁移。",
                "备份含符合条件的会话和工程原件，内容可能敏感。请将独立回执另存到快照所在目录之外。原工程保留。",
                "选择已有快照及单独保管的可信回执。将复核完整文件清单，不修改原件。",
                "只恢复到尚不存在的新目录。选择可信回执并复核输出位置，原工程与快照都将保留。恢复后请在工作台打开新工程。",
                "交给另一台电脑或其他账户。仅支持符合条件的单用户工程、文本文件和普通问答。请先核查敏感信息，二进制数据需另行保管。回执须通过独立可信渠道传递。",
                "选择交接包目录和从发送方单独取得的回执。校验文件完整性，不能证明发送方身份。请勿使用包内附带的回执。",
                "仅接收可信交接包。核验后在新目录重建工程及普通问答，不转移账户授权。接收后请先审查文件，再决定是否运行代码。"}[mode];
            run.Text=new[]{"","开始检查","开始备份","开始验证","开始恢复","生成交接包","开始核验","确认接收"}[mode];
            status.Text="";
            RefreshRun();
        }

        void RefreshRun() {
            run.Enabled=!busy && mode>0 && (!Writes || consent.Checked) &&
                !String.IsNullOrWhiteSpace(boxes[0].Text) && (!Writes || !String.IsNullOrWhiteSpace(boxes[1].Text)) &&
                (mode==1 || !String.IsNullOrWhiteSpace(boxes[2].Text));
        }

        void Browse(int index) {
            if (index==2) {
                using (FileDialog dialog=Exporting ? (FileDialog)new SaveFileDialog {
                        FileName=mode==5 ? "SCIAuto-transfer-receipt.json" : "SCIAuto-receipt.json"} : new OpenFileDialog()) {
                    dialog.InitialDirectory=UserFolder();
                    dialog.Title="选择独立保管的回执文件"; dialog.Filter="独立回执 (*.json)|*.json"; dialog.RestoreDirectory=true;
                    if (dialog.ShowDialog(this)==DialogResult.OK) boxes[index].Text=dialog.FileName;
                }
            } else using (var dialog=new FolderBrowserDialog { Description=index==0 ? "请选择"+names[0].Text : "请选择存放新目录的上级文件夹" }) {
                if (dialog.ShowDialog(this)==DialogResult.OK)
                    boxes[index].Text=index==0 ? dialog.SelectedPath : Path.Combine(dialog.SelectedPath,
                        (mode==2 ? "快照-" : mode==5 ? "交接-" : mode==7 ? "接收工程-" : "恢复工程-")+DateTime.Now.ToString("yyyyMMdd-HHmmss"));
            }
        }

        async Task Execute() {
            if (!run.Enabled || busy) return;
            string op=keys[mode], source=boxes[0].Text, target=boxes[1].Text, receipt=boxes[2].Text;
            busy=true;
            foreach (Control c in Controls) if (c!=status && c!=info) c.Enabled=false;
            status.Text="正在核对工程与文件，请保留原件并等待完成…";
            try {
                if (Writes) GuardDestination(plan,target);
                if (Exporting) GuardDestination(plan,receipt);
                status.Text=await Task.Run(()=>plan.RunWhileIdle(ready,()=>MigrationBridge.Run(plan,op,source,target,receipt)));
            } catch (Exception ex) { status.Text="操作未完成。"+ex.Message; }
            finally {
                busy=false;
                foreach (Control c in Controls) c.Enabled=true;
                tabs[mode].Enabled=false;
                consent.Checked=false;
                RefreshRun();
                status.Select(0,0);
                status.Focus();
            }
        }
    }
}
