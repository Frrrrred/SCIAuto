// Compile alongside Bootstrap.cs with /main:BootstrapLayout and /win32icon:SCIAutoTray.ico.
// Only injected callbacks run here. The installer, tray and wizard are never started.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;
using System.Windows.Forms;

internal static class BootstrapLayout {
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr CommandLineToArgvW(string command, out int count);
    [DllImport("kernel32.dll")]
    static extern IntPtr LocalFree(IntPtr memory);

    static void CheckInstallerContracts() {
        Check(LegacyMigration.CanOffer(new string[0],true,false), "show the migration option on interactive upgrade");
        foreach (string arg in new[]{"--quiet","--repair","--msi","--configure","--extract-msi"})
            Check(!LegacyMigration.CanOffer(new[]{arg},true,false),"no implicit migration "+arg);
        Check(!LegacyMigration.CanOffer(new string[0],false,false), "foreign install");
        Check(!LegacyMigration.CanOffer(new string[0],true,true), "mixed ownership");
        Check(!LegacyMigration.ValidRequest(new[]{"--quiet","--migrate","--msi"}), "conflicting deploy methods");
        Check(!LegacyMigration.ValidRequest(new[]{"--migrate","--repair"}), "do not migrate on repair");
        Check(!LegacyMigration.ValidRequest(new[]{"--quiet","--msi","--repair"}), "no MSI update on repair");
        Check(!LegacyMigration.ValidRequest(new[]{"--configure","--repair"}), "no setup side effects on repair");
        Check(LegacyMigration.ValidRequest(new[]{"--repair","--quiet"}), "standalone quiet repair");
        var transfer=new[]{UpdateHandoff.Flag,"v1.0.0-r20","v1.0.0-r19",new string('a',40),new string('b',32),"13"};
        Check(UpdateHandoff.Valid(transfer,transfer[1]),"new revision can acknowledge update");
        Check(!UpdateHandoff.Valid(transfer,transfer[2]),"wrong installer");
        foreach(string prior in new[]{"v1.0.0-r20","v1.0.0-r21","v1.0.0-r19-dev","v2.0.0-r1",""}) {
            transfer[2]=prior;
            Check(!UpdateHandoff.Valid(transfer,transfer[1]),"update must be forward within series");
        }
        string current="{3A51F60E-BA8F-577E-B32F-3495B2B9F9D4}";
        string older="{2D9ED275-9364-5B39-AEBE-10F5A530914B}";
        Check(LegacyMigration.ProductCode("1.0.0")==current,"packager product namespace");
        Check(LegacyMigration.ProductCode("0.9.0")==older,"legacy product code");
        var target=new Version(1,0,0,0);
        Check(LegacyMigration.Historical(older,"0.9.0",target),"older SCIAuto release");
        Check(!LegacyMigration.Historical(older,"0.8.4",target),"mismatched code");
        Check(!LegacyMigration.Historical(older,"0.9.0",new Version(0,8,9)),"no downgrade");
        Check(!LegacyMigration.Historical(current,"1.0.0",target),"same product is not a historical version");
        Check(!LegacyMigration.Historical(older,"0.09.0",target),"noncanonical version");
        Check(!LegacyMigration.Historical(older,null,target),"unknown version");
        Check(LegacyMigration.Unique(new string[0],current,false)==null,"fresh install");
        Check(LegacyMigration.Unique(new[]{older},current,false)==older,"one old product");
        Check(LegacyMigration.Unique(new[]{current.ToLowerInvariant()},current,true)==current,"duplicate current product");
        try {
            LegacyMigration.Unique(new[]{current.ToLowerInvariant()},current,false);
            throw new Exception("advertised products are not installed");
        } catch (IOException) { }
        try {
            LegacyMigration.Unique(new[]{older},current,true);
            throw new Exception("two products cannot be mixed");
        } catch (IOException) { }
        Check(LegacyMigration.ValidRequest(new[]{"--quiet","--migrate"}), "explicit unattended migration");
        Check(!LegacyMigration.ValidRequest(new[]{"--migrate"}), "never hide the migration choice");
        Check(!LegacyMigration.ValidRequest(new[]{"--quiet","--quiet","--migrate"}), "ambiguous migration");
        var app=Path.Combine(Setup.InstallDirectory,"SCIAuto.exe");
        Check(LegacyMigration.Owned("SCIAuto","SCIAuto",3,app), "local product component");
        Check(!LegacyMigration.Owned("SCIAuto","Other",3,app), "wrong publisher");
        Check(!LegacyMigration.Owned("SCIAuto","SCIAuto",2,app), "advertised or absent component");
        Check(!LegacyMigration.Owned("SCIAuto","SCIAuto",3,app+".backup"), "foreign executable");
        Check(!Setup.ValidExtraction(new[]{"--quiet","--extract-quick","out"}), "mixed quiet/quick");
        Check(!Setup.ValidExtraction(new[]{"--quiet","--EXTRACT-MSI","out"}), "mixed quiet/msi");
        Check(!Setup.ValidExtraction(new[]{"--extract-quick","--quiet"}), "missing extract target");
        Check(Setup.ValidExtraction(new[]{"--extract-quick","out"}), "portable extraction");
        Check(!PortablePayload.Allowed(Setup.InstallDirectory), "registered installation root");
        Check(!PortablePayload.Allowed(Setup.InstallDirectory + @"\nested\"), "registered installation subtree");
        Check(!PortablePayload.Allowed(@"C:\"), "drive root");
        Check(PortablePayload.Allowed(Setup.InstallDirectory + "-test"), "unrelated sibling");
        Check(Setup.InstallStage("等待 Windows 校验") == 0, "no estimated progress");
        Check(Setup.InstallStage("Action start 0:34:15: CostInitialize.") == 1, "begin preparing files");
        Check(Setup.InstallStage("操作开始 0:34:16: InstallFiles。") == 2, "localized file action");
        Check(Setup.InstallStage("InstallFiles\nInstallFinalize") == 3, "latest stage wins");
        Check(Setup.InstallStage("InstallFinalize\nRollback") == 4, "rollback cannot report success");
        const string msi = @"C:\QA Folder\SCIAuto.msi";
        const string clean = "/i \"C:\\QA Folder\\SCIAuto.msi\" /qn /norestart";
        Check(Setup.InstallArguments(msi, false) == clean, "fresh or major upgrade");
        Check(Setup.InstallArguments(msi, true) == clean + " REINSTALL=ALL REINSTALLMODE=vamus", "in-place update");
        Check(!Setup.InstalledForUser(null, code => { throw new Exception("queried missing code"); }), "no product code");
        foreach (int stateCode in new[] { -2, -1, 1, 2, 5 })
            Check(Setup.InstalledForUser("product", code => code == "product" ? stateCode : -2) == (stateCode == 5),
                "replace only the current user's installed product");
        const string sid = "S-1-5-21-101-102-103-1001", state = @"C:\Teams Lab\State";
        // Desktop.cs hashes SID|lowercase absolute path|lowercase desktop. Never open a real event.
        Check(Setup.TrayStopEventName(sid, state, "Default") == @"Local\SCIAutoTrayStop-a07bb873ea2c", "Default desktop key");
        Check(Setup.TrayStopEventName(sid, @"C:\TEAMS LAB\.\state", "LAB 2") == @"Local\SCIAutoTrayStop-b2b88e6455ab", "isolated desktop key");
        Check(Setup.TrayStopEventName(sid, state, null) == null, "unknown desktop must not signal another desktop");
        string testMutex = @"Local\SCIAuto-Test-" + Guid.NewGuid().ToString("N");
        using (var tray = new Mutex(false, testMutex)) {
            Check(!Setup.WaitForTrayExit(testMutex, 0), "do not replace the files of an active tray");
        }
        Check(Setup.WaitForTrayExit(testMutex, 0), "exit check must release its own handle");
        CheckSafeUpgrade();
        var args = new[] { "--configure", @"--python=C:\Program Files\Python\python.exe",
            @"--library=\\NAS\Shared folder\docs\", "--value=a\\\"b", "", "--quiet" };
        int count;
        IntPtr parsed = CommandLineToArgvW("SCIAuto.exe " + Setup.WizardArguments(args), out count);
        Check(parsed != IntPtr.Zero, "could not parse wizard command");
        try {
            Check(count == args.Length + 1, "wizard argument count");
            for (int i = 0; i < args.Length; i++)
                Check(Marshal.PtrToStringUni(Marshal.ReadIntPtr(parsed, (i + 1) * IntPtr.Size)) == args[i], "wizard argument " + i);
        } finally { LocalFree(parsed); }
        Console.WriteLine("Per-desktop event names and wizard arguments OK");
    }

    static void ExpectBlocked(Action check) {
        try { check(); }
        catch (IOException) { return; }
        throw new InvalidOperationException("Upgrade did not stop on busy or ambiguous state");
    }

    static void CheckSafeUpgrade() {
        string temp = Path.Combine(Path.GetTempPath(), "test-upgrade-" + Guid.NewGuid().ToString("N"));
        string stop = Setup.TrayStopEventName("temporary-sid",temp,"test");
        Action check = () => Setup.RequireIdleForInstall(temp,stop);
        check();
        using (var tray = new Mutex(false,stop.Replace("SCIAutoTrayStop-", "SCIAutoTray-")))
            ExpectBlocked(check);
        using (var signal = new EventWaitHandle(false,EventResetMode.ManualReset,stop)) {
            ExpectBlocked(check);
            Check(!signal.WaitOne(0), "an upgrade must not request automatic tray exit");
        }
        Directory.CreateDirectory(temp);
        foreach (string file in new[]{"local-server.json","host-pair-daemon.json"}) {
            string record = Path.Combine(temp,file);
            try {
                File.WriteAllText(record, "non-json");
                ExpectBlocked(check);
                File.WriteAllText(record, "{\"pid\":" + Process.GetCurrentProcess().Id + "}");
                ExpectBlocked(check);
                File.WriteAllText(record, "{\"pid\":2147483647}");
                check();
                Check(File.Exists(record), "stale service records are never removed during inspection");
            } finally { File.Delete(record); }
        }
        Directory.Delete(temp);
        ExpectBlocked(() => Setup.RequireIdleForInstall(temp,null));
    }

    static void CheckPayload() {
        var known = new byte[]{97,98,99};
        var digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
        Check(Setup.MatchesInstalledBinary(new MemoryStream(known), digest), "Expected desktop executable");
        Check(!Setup.MatchesInstalledBinary(new MemoryStream(new byte[]{97,98,100}), digest), "Stale desktop executable");
        byte[] data = new byte[2 * 1024 * 1024 + 17];
        data[0] = 123;
        data[data.Length - 1] = 45;
        byte[] expected;
        using (var hash = SHA256.Create()) expected = hash.ComputeHash(data);
        using (var source = new MemoryStream())
        using (var output = new MemoryStream()) {
            source.Write(data, 0, data.Length);
            source.WriteByte(255); // Bytes outside the declared payload must not be consumed.
            source.Position = 0;
            var steps = new System.Collections.Generic.List<string>();
            Setup.CopyPayload(source, output, data.Length, expected, steps.Add);
            Check(output.ToArray().SequenceEqual(data) && source.Position == data.Length, "exact payload");
            Check(steps.Count >= 2 && steps[0].Contains("%") && steps.Last().EndsWith("100%"), "verified extraction feedback");
            source.Position = 0;
            expected[0] ^= 1;
            steps.Clear();
            try {
                Setup.CopyPayload(source, Stream.Null, data.Length, expected, steps.Add);
                throw new Exception("corruption not detected");
            } catch (InvalidDataException) { Check(!steps.Any(step => step.EndsWith("100%")), "premature success"); }
            source.Position = 0;
            try {
                Setup.CopyPayload(source, Stream.Null, data.Length + 2, expected, steps.Add);
                throw new Exception("truncation not detected");
            } catch (EndOfStreamException) { }
        }
        Console.WriteLine("Single-pass payload extraction, progress, corruption and truncation OK");
    }

    static void Check(bool ok, string message) {
        if (!ok) throw new Exception(message);
    }

    static void Wait(Func<bool> ready) {
        var clock = Stopwatch.StartNew();
        while (!ready()) {
            if (clock.ElapsedMilliseconds > 5000) throw new TimeoutException();
            Application.DoEvents();
            Thread.Sleep(5);
        }
    }

    static void Capture(Form window, string folder, string name) {
        if (folder == null) return;
        using (var bitmap = new Bitmap(window.Width, window.Height)) {
            window.DrawToBitmap(bitmap, new Rectangle(Point.Empty, window.Size));
            Point point = window.PointToScreen(Point.Empty);
            point.Offset(-window.Left, -window.Top);
            using (var image = bitmap.Clone(new Rectangle(point, window.ClientSize), bitmap.PixelFormat))
                image.Save(Path.Combine(folder, name + ".png"), System.Drawing.Imaging.ImageFormat.Png);
        }
    }

    static InstallWindow Open(Func<Action<string>, int> run, float designDpi = 96f) {
        var window = new InstallWindow(run, designDpi) {
            Opacity = 0, ShowInTaskbar = false, StartPosition = FormStartPosition.Manual,
            Location = new Point(-30000, -30000)
        };
        window.Show();
        Application.DoEvents();
        // DoEvents tears down the temporary message loop. Bind BackgroundWorker to this test's UI thread.
        SynchronizationContext.SetSynchronizationContext(new WindowsFormsSynchronizationContext());
        return window;
    }

    static void CheckDiagnostics(InstallWindow window, bool enabled) {
        var button = window.Controls.Find("setupLoopback", true).SingleOrDefault() as Button;
        Check(button != null && button.Visible && button.Enabled == enabled &&
              button.Text.Contains("连接诊断") && button != window.AcceptButton && button != window.CancelButton,
              "Connection diagnostics must be a separate action, available only outside installation");
        Check(TextRenderer.MeasureText(button.Text, button.Font).Width <= button.Width, "clipped diagnostic action");
    }

    static void CheckLayout(InstallWindow window) {
        CheckDiagnostics(window, window.Primary.Enabled);
        foreach (Control c in window.Controls) {
            Check(c.Visible && window.ClientRectangle.Contains(c.Bounds), "clipped control " + c.Text + " " + c.Bounds);
            if (c is Label && c.Text != Setup.InstallDirectory)
                Check(c.PreferredSize.Width <= c.Width && c.PreferredSize.Height <= c.Height, "clipped text " + c.Text);
            foreach (Control other in window.Controls) {
                if (c != other && c.Bounds.IntersectsWith(other.Bounds))
                    throw new Exception("overlap " + c.Text + " " + c.Bounds + " and " + other.Text + " " + other.Bounds);
            }
        }
    }

    static Label Status(InstallWindow window, string name) {
        foreach (Control c in window.Controls)
            if (c is Label && c.AccessibleName == name) return (Label)c;
        throw new Exception("Missing installation feedback: " + name);
    }

    static void RejectApproval(Action operation) {
        try { operation(); }
        catch (IOException) { return; }
        catch (ArgumentException) { return; }
        throw new Exception("Unexpected approval success");
    }

    internal static void CheckEnvironmentApproval(string folder) {
        var parent=Path.Combine(folder ?? Path.GetTempPath(), "approval-"+Guid.NewGuid().ToString("N"));
        string app=Directory.CreateDirectory(Path.Combine(parent,"应用")).FullName;
        string env=Path.Combine(app,"desktop.env");
        string proof=Path.Combine(parent,"独立 审批.approval");
        string save="--export-desktop-env-approval=";
        string keep="--keep-desktop-env-approval=";
        string[] approved={"--quiet",keep+proof};
        Func<string,bool> yes=path=>path==env;
        RejectApproval(()=>Setup.ExportEnvironmentApproval(new[]{save+proof}, app, yes));
        File.WriteAllText(env,"synthetic-test-config-4192");
        RejectApproval(()=>Setup.ExportEnvironmentApproval(new[]{save+proof}, app, p=>false));
        RejectApproval(()=>Setup.ExportEnvironmentApproval(new[]{"--quiet",save+proof}, app, yes));
        RejectApproval(()=>Setup.ExportEnvironmentApproval(new[]{save+Path.Combine(app,"internal")}, app, yes));
        RejectApproval(()=>Setup.ExportEnvironmentApproval(new[]{save+"relative.approval"}, app, yes));
        RejectApproval(()=>Setup.ExportEnvironmentApproval(new[]{save+@"\\example.invalid\share\receipt"}, app, yes));
        Check(!File.Exists(proof),"approval declined or missing input");
        int prompts=0;
        Setup.ExportEnvironmentApproval(new[]{save+proof}, app, p=>{
            prompts++;
            try { File.WriteAllText(env,"concurrent edit"); throw new Exception("unlocked environment"); }
            catch (IOException) { }
            return yes(p);
        });
        Check(prompts==1,"approval must require explicit confirmation");
        byte[] raw=File.ReadAllBytes(proof);
        Check(!System.Text.Encoding.ASCII.GetString(raw).Contains("synthetic-test-config"),"private configuration leaked");
        RejectApproval(()=>Setup.ExportEnvironmentApproval(new[]{save+proof}, app, yes));
        Check(raw.SequenceEqual(File.ReadAllBytes(proof)),"must not overwrite a receipt");
        string pin=Setup.EnvironmentApproval(approved,app);
        using (UserInstall.HoldEnvironment(app,pin,null)) { }
        Check(Setup.EnvironmentApproval(new[]{"--quiet","--keep-desktop-env="+pin})==pin,"old contract");
        RejectApproval(()=>Setup.EnvironmentApproval(new[]{keep+proof},app));
        RejectApproval(()=>Setup.EnvironmentApproval(new[]{"--quiet",keep+proof,"--repair"},app));
        RejectApproval(()=>Setup.EnvironmentApproval(new[]{"--quiet",keep+proof,"--keep-desktop-env="+pin},app));
        RejectApproval(()=>Setup.EnvironmentApproval(approved,Directory.CreateDirectory(Path.Combine(parent,"other")).FullName));
        File.WriteAllText(env,"changed");
        RejectApproval(()=>{ using (UserInstall.HoldEnvironment(app,pin,null)) { } });
        raw[raw.Length/2]^=1;
        File.WriteAllBytes(proof,raw);
        RejectApproval(()=>Setup.EnvironmentApproval(approved,app));
        File.WriteAllBytes(proof,new byte[8192]);
        RejectApproval(()=>Setup.EnvironmentApproval(approved,app));
        Check(File.ReadAllText(env)=="changed","the approved file must never be restored or overwritten");
    }

    static void CheckUserInstall(string folder) {
        Check(Setup.UseMsi(false, false, true), "existing MSI must keep its installer");
        Check(!Setup.UseMsi(false, false, false), "new standard installation");
        Check(!Setup.UseMsi(true, false, false), "upgrade a registered user installation");
        Check(Setup.UseMsi(false, true, false), "explicit MSI");
        Check(!Setup.CanSkipQuiet(true, true, false), "missing shortcuts need repair");
        Check(!Setup.CanSkipQuiet(true, false, true), "changed build needs update");
        Check(!Setup.CanSkipQuiet(false, true, true), "no unregistered shortcut reuse");
        Check(Setup.CanSkipQuiet(true, true, true), "unchanged registered deployment");
        Check(Setup.OpenAfterInstall(false,new string[0]), "normal GUI must reach the workbench after configuration");
        Check(!Setup.OpenAfterInstall(true,new string[0]), "no workbench on unattended install");
        Check(!Setup.OpenAfterInstall(false,new[]{"--configure"}), "preserve explicit setup requests");
        Check(!Setup.OpenAfterInstall(false,new[]{"--mode=local-python"}), "preserve scripted configuration");
        try {
            Setup.UseMsi(true,true,false);
            throw new Exception("MSI and current-user registration must not overlap");
        } catch (IOException) { }
        var parent = Path.Combine(folder ?? Path.GetTempPath(), "transaction-" + Guid.NewGuid().ToString("N"));
        var app = Path.Combine(parent, "app");
        var stage = Path.Combine(parent, "stage");
        Directory.CreateDirectory(app);
        Directory.CreateDirectory(stage);
        var file = Path.Combine(app, "SCIAuto.exe");
        var other = Path.Combine(app, "research.txt");
        var candidate = Path.Combine(stage, "SCIAuto.exe");
        var paths = new[] {"SCIAuto.exe", @"third_party\license"};
        var extra = Path.Combine(stage, paths[1]);
        Directory.CreateDirectory(Path.GetDirectoryName(extra));
        File.WriteAllText(file, "original");
        File.WriteAllText(other, "untouched");
        File.WriteAllText(candidate, "new");
        File.WriteAllText(extra, "added");
        bool failed = false;
        try {
            UserInstall.Publish(stage, app, paths, () => {throw new InvalidOperationException("registration");});
        } catch(InvalidOperationException) {failed=true;}
        Check(failed && File.ReadAllText(file)=="original" && !File.Exists(Path.Combine(app,paths[1])), "rollback");
        Check(File.ReadAllText(other)=="untouched", "never discard unrelated files");
        File.WriteAllText(candidate, "new");
        File.WriteAllText(extra, "added");
        UserInstall.Publish(stage, app, paths, () => Check(File.ReadAllText(file)=="new","registration order"));
        Check(File.ReadAllText(other)=="untouched" && File.ReadAllText(Path.Combine(app,paths[1]))=="added", "upgrade");
        File.WriteAllText(candidate, "pending");
        File.WriteAllText(extra, "locked");
        try {
            UserInstall.Publish(stage,app,paths,() => {},false);
            throw new Exception("unexpected adoption of a conflicting program");
        } catch (IOException) { }
        Check(File.ReadAllText(file)=="new" && File.Exists(candidate),"fresh conflict");
        try {
            UserInstall.Publish(stage,app,paths,() => {},false,null,true);
            throw new Exception("unexpected recovery of a changed file");
        } catch (IOException) { }
        File.WriteAllText(candidate,"new");
        File.WriteAllText(extra,"added");
        UserInstall.Publish(stage,app,paths,() => {},false,null,true);
        Check(File.Exists(candidate) && File.Exists(extra), "retry reuses only identical migration files");
        FileStream held=null;
        try {
            UserInstall.Publish(stage,app,paths,() => {
                held=File.Open(Path.Combine(app,paths[1]),FileMode.Open,FileAccess.Read,FileShare.None);
                throw new InvalidOperationException("simulated shell failure");
            });
            throw new Exception("expected incomplete rollback");
        } catch (IOException e) {
            Check(e.InnerException is AggregateException,"report errors while rolling back");
        } finally { if (held!=null) held.Dispose(); }
        Check(File.ReadAllText(file)=="new", "a busy file must not prevent other rollbacks");
        string archive=Path.Combine(app,"python-test-amd64.zip");
        File.WriteAllBytes(archive, new byte[]{97,98,99});
        var archiveName=Path.GetFileName(archive);
        var stagedArchive=Path.Combine(stage,archiveName);
        var previous=new[]{new string('a',64)+"  "+archiveName};
        File.Copy(archive,stagedArchive);
        using (File.OpenRead(archive)) {
            UserInstall.Publish(stage,app,new[]{archiveName},()=>{},true,previous);
            Check(File.Exists(stagedArchive),"leave identical owned runtime in place");
        }
        File.WriteAllBytes(archive,new byte[]{97,98,100});
        UserInstall.Publish(stage,app,new[]{archiveName},()=>{},true,previous);
        Check(!File.Exists(stagedArchive) && File.ReadAllText(archive)=="abc","repair same-sized runtime damage");
        string prior="ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  python-test-amd64.zip";
        Check(UserInstall.Retired(app,new[]{prior},paths).Single()==archive, "retire only an owned matching archive");
        File.WriteAllText(archive,"local");
        Check(!UserInstall.Retired(app,new[]{prior},paths).Any(), "preserve changes outside the new package");
        Check(!UserInstall.Retired(app,new[]{prior.Substring(0,66)+@"..\research.txt"},paths).Any(), "reject untrusted index paths");
        string env=Path.Combine(app,"desktop.env");
        File.WriteAllText(env,"custom");
        File.WriteAllText(Path.Combine(stage,"desktop.env"),"default");
        UserInstall.Publish(stage,app,new[]{"desktop.env"},()=>{},true);
        Check(File.ReadAllText(env)=="custom","keep user Docker settings during an update");
        Check(!UserInstall.CanRemove(env), "preserve modified Docker settings on uninstall");
        string approved;
        using (var hash=SHA256.Create())
            approved=BitConverter.ToString(hash.ComputeHash(File.ReadAllBytes(env))).Replace("-","");
        string keep="--keep-desktop-env="+approved;
        Check(Setup.EnvironmentApproval(new[]{"--quiet",keep})==approved,"explicit quiet restore");
        foreach (var invalid in new[]{new[]{keep}, new[]{"--quiet",keep,"--msi"},new[]{"--quiet",keep+"0"},
                                      new[]{"--quiet","--keep-desktop-env="+new string('z',64)}}) {
            try {
                Setup.EnvironmentApproval(invalid);
                throw new Exception("mixed or malformed environment approval accepted");
            } catch (ArgumentException) { }
        }
        foreach (string digest in new[]{null,new string('0',64)}) {
            try {
                using (UserInstall.HoldEnvironment(app,digest,null)) { }
                throw new Exception("unconfirmed environment reused");
            } catch (IOException) { }
        }
        using (var consent=UserInstall.HoldEnvironment(app,approved,null)) {
            try {
                File.WriteAllText(env,"changed");
                throw new Exception("retained environment must stay stable");
            } catch (IOException) { }
            UserInstall.Publish(stage,app,new[]{"desktop.env"},()=>{},false,retained:consent);
            try {
                UserInstall.Publish(stage,app,new[]{"desktop.env","SCIAuto.exe"},()=>{},false,retained:consent);
                throw new Exception("approval of settings allowed a binary collision");
            } catch (IOException) { }
        }
        Check(File.ReadAllText(env)=="custom","reinstall keeps approved settings byte-identical");
        using (var consent=UserInstall.HoldEnvironment(app,null,p=>p==env))
            Check(consent!=null,"interactive confirmation shares the file guard");
        File.WriteAllText(env,"changed");
        try {
            using (UserInstall.HoldEnvironment(app,approved,null)) { }
            throw new Exception("stale digest accepted");
        } catch (IOException) { }
        try {
            UserInstall.SafePath(app, @"..\research.txt");
            throw new Exception("unsafe path allowed");
        } catch (InvalidDataException) { }
    }

    static void CheckResume(string folder) {
        const string digest="ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
        var dir = Path.Combine(folder ?? Path.GetTempPath(), "resume-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        var app = Path.Combine(dir, "SCIAuto.exe");
        var wheel = Path.Combine(dir, "library.whl");
        var manifest = new[] {digest+"  SCIAuto.exe", digest+"  library.whl"};
        try {
            File.WriteAllBytes(app, new byte[] {97,98,99});
            Check(!Setup.PayloadMatches(dir,manifest), "missing wheel must repair");
            File.WriteAllBytes(wheel,new byte[] {97,98,99});
            Check(Setup.PayloadMatches(dir,manifest), "identical payload may continue setup");
            Check(!Setup.PayloadMatches(dir,new string[0]), "missing index");
            Check(!Setup.PayloadMatches(dir,new[] {digest+"  library.whl"}), "missing executable index");
            Check(!Setup.PayloadMatches(dir,new[] {"bad entry"}), "malformed index");
            File.WriteAllBytes(wheel,new byte[] {97,98,100});
            Check(!Setup.PayloadMatches(dir,manifest), "same version, different wheel must install");
        } finally {
            File.Delete(app);
            File.Delete(wheel);
            Directory.Delete(dir);
        }
        foreach (int choice in new[] {0,1,2}) {
            int installs=0, resumes=0, reviews=0;
            using (var window = Open(report => { installs++; return 0; })) {
                window.OfferResume(report => { resumes++; return 0; });
                Check(window.Primary.Text == "继续配置" && window.Dismiss.Text == "关闭","no implicit reinstall");
                if (choice==2) {
                    window.OfferRepair(()=>{reviews++; window.Close();});
                    Check(window.CancelButton != window.Dismiss && window.Dismiss.Text=="修复安装", "explicit preview only");
                }
                CheckLayout(window);
                if (choice!=0) window.Dismiss.PerformClick(); else window.Primary.PerformClick();
                Wait(() => !window.Visible);
                Check(installs==0 && resumes==(choice==0 ? 1 : 0) && reviews==(choice==2 ? 1 : 0),"selected action only");
            }
        }
    }

    static void CheckQuickLaunch(string folder) {
        using (var window=Open(report => 0)) {
            window.OfferMigration(null,"0.9.0");
            Check(window.Primary.Text=="迁移并更新" && window.Stage.Text.Contains("0.9.0"),"show exact legacy version");
            Check(window.Quick==null || !window.Quick.Visible,"never offer parallel MSI when product codes differ");
            CheckLayout(window);
            window.Dismiss.PerformClick();
            Check(window.IsDisposed,"declining must keep old version");
        }
        using (var window=Open(report => 0)) {
            window.OfferMigration(null);
            Check(window.Primary.Text=="继续迁移" && (window.Quick==null || !window.Quick.Visible),"resume without mixing registrations");
            window.Primary.PerformClick();
            Wait(()=>window.IsDisposed);
        }
        int migrated=0, preserved=0;
        using (var window=Open(report => {migrated++;return 0;})) {
            window.OfferMigration(report => {preserved++;return 0;});
            Check(window.Primary.Text=="迁移并更新" && window.Quick.Text=="沿用 MSI", "explicit migration choice");
            CheckLayout(window);
            window.Primary.PerformClick();
            Wait(()=>window.IsDisposed);
            Check(migrated==1 && preserved==0,"only the selected migration");
        }
        using (var window=Open(report => {migrated++;return 0;})) {
            window.OfferMigration(report => ++preserved==1 ? 1618 : 0);
            window.Quick.PerformClick();
            Wait(()=>window.Primary.Enabled);
            window.Dismiss.PerformClick();
            Wait(()=>window.IsDisposed);
            Check(migrated==1 && preserved==2,"MSI retry must never migrate");
        }
        using (var window=Open(report => {throw new LegacyMigration.SourceChanged();})) {
            window.OfferMigration(null,"0.9.0");
            window.Primary.PerformClick();
            Wait(()=>window.Primary.Enabled);
            Check(!window.Dismiss.Visible && window.Primary.Text=="关闭" &&
                window.Stage.Text.Contains("重新打开"),"do not retry a stale source");
        }
        int calls = 0, installs = 0;
        using (var window = Open(report => { installs++; return 0; })) {
            window.OfferQuick(report => { calls++; return 0; });
            CheckLayout(window);
            Capture(window, folder, "quick-choice");
            Check(window.Primary.Text == "安装" && window.CancelButton == window.Dismiss, "preserve install and cancel");
            window.Quick.PerformClick();
            window.Primary.PerformClick();
            Wait(() => !window.Visible);
            Check(calls == 1 && installs == 0, "portable choice must never start MSI");
        }
        using (var window = Open(report => { installs++; return 0; })) {
            window.OfferQuick(report => { throw new IOException("目标目录已存在"); });
            window.Quick.PerformClick();
            Wait(() => window.Primary.Enabled);
            Check(window.Stage.Text.Contains("已存在") && installs == 0, "no fallback after failed extraction");
            Check(window.Dismiss.Text == "重试解压" && window.CancelButton == window.Primary, "retry only the selected action");
            window.Dismiss.PerformClick();
            Wait(() => window.Primary.Enabled);
            Check(installs == 0, "retry does not install");
        }
        using (var window = Open(report => 0)) {
            window.OfferUpgrade();
            Check(window.Primary.Text == "更新" && window.Quick == null, "registered installs offer updates");
            CheckLayout(window);
        }
        using (var window = Open(report => 0)) {
            window.OfferQuick(report => { report(Setup.PortableReady); return 0; });
            window.Quick.PerformClick();
            Wait(() => window.Primary.Enabled);
            Check(window.Visible && !window.Dismiss.Visible && window.Stage.Text.Contains("解压"), "launch failure must preserve published files");
            Check(Status(window,"安装说明").Text.Contains("SCIAuto.exe"), "reopen the extracted copy");
        }
    }

    static void CheckWaitAndRetry(string folder) {
        int attempts = 0;
        using (var release = new ManualResetEvent(false))
        using (var window = Open(report => {
            if (++attempts > 1) return 0;
            report("正在安装新版 SCIAuto…");
            release.WaitOne(5000);
            return 1618;
        })) {
            window.Primary.PerformClick();
            CheckDiagnostics(window, false);
            var elapsed = Status(window, "已用时间");
            var hint = Status(window, "安装说明");
            string start = elapsed.Text;
            Check(start.Contains("00:00") && hint.Text.Contains("工作台"), "missing initial timing guidance");
            Wait(() => window.Stage.Text == "正在安装新版 SCIAuto…");
            Wait(() => elapsed.Text != start);
            Check(elapsed.Text.StartsWith("已用时间"), "elapsed installation time did not advance");
            Capture(window, folder, "updating");
            window.RefreshWait(TimeSpan.FromSeconds(29));
            Check(!hint.Text.Contains("最小化"), "premature long wait hint");
            window.RefreshWait(TimeSpan.FromSeconds(30));
            Check(hint.Text.Contains("最小化"), "long wait guidance");
            window.RefreshWait(TimeSpan.FromSeconds(135));
            Check(hint.Text.Contains("校验") && hint.Text.Contains("最小化"), "missing Windows validation guidance");
            Check(elapsed.Text.Contains("02:15") && !window.Primary.Enabled, "long install time");
            Check(hint.PreferredSize.Width <= hint.Width, "clipped waiting hint");
            Capture(window, folder, "long-wait");
            release.Set();
            Wait(() => window.Result == 1618);
            CheckDiagnostics(window, true);
            Check(hint.Text.Contains("其他安装") && window.Dismiss.Text == "重试", "missing retry guidance");
            Check(window.Primary.Text == "关闭" && window.CancelButton == window.Primary, "Escape should not retry");
            CheckLayout(window);
            Capture(window, folder, "retry");
            window.Dismiss.PerformClick();
            Wait(() => !window.Visible);
            Check(attempts == 2 && window.Result == 0, "retry must start once and succeed");
        }
    }

    static void CheckDeferredSetup(string folder) {
        int calls = 0;
        using (var window = Open(report => {
            calls++;
            report(Setup.Configuring);
            report(Setup.ConfigurationPending);
            return 0;
        })) {
            window.Primary.PerformClick();
            Wait(() => !window.Visible || window.Primary.Enabled);
            Check(window.Visible && window.Result == 0 && window.Primary.Text == "完成", "missing configuration handoff");
            Check(window.Stage.Text.Contains("已安装") && window.Stage.Text.Contains("稍后配置"), "explain that installation succeeded");
            Check(!window.Dismiss.Visible && Status(window, "安装说明").Text.Contains("配置 SCIAuto 环境"), "provide settings shortcut");
            Capture(window, folder, "deferred");
            window.Primary.PerformClick();
            Check(!window.Visible && calls == 1, "deferring setup must not reinstall");
        }
    }

    static void CheckDpi(string folder, int percent) {
        // Exercise the original WinForms autoscale pass, including changes to each label's font.
        // Scaling an already constructed window cannot reproduce the initial layout bug.
        float dpi;
        using (var desktop = Graphics.FromHwnd(IntPtr.Zero)) dpi = desktop.DpiX;
        float designDpi = dpi * 100 / percent;
        using (var window = Open(report => { throw new Exception("unexpected installation"); }, designDpi)) {
            foreach (Control c in window.Controls) {
                if (c is Label || c is Button)
                    c.Font = new Font(c.Font.FontFamily, c.Font.Size * 96 / designDpi, c.Font.Style);
            }
            Console.WriteLine("Scale {0}% client {1}", percent, window.ClientSize);
            foreach (Control c in window.Controls) {
                if (c.Text == Setup.InstallDirectory) Console.WriteLine("Path {0} stage {1}", c.Bounds, window.Stage.Bounds);
            }
            Capture(window, folder, "dpi-" + percent);
            CheckLayout(window);
            if (percent == 200) {
                // A 1024x768 display with a 96px taskbar.
                var area = new Rectangle(0, 0, 1024, 672);
                window.Location = area.Location;
                window.FitToWorkArea(area);
                Check(area.Contains(window.Bounds), "scaled installer outside work area");
                CheckLayout(window);
                Console.WriteLine("200% work area {0}, window {1}, primary {2}, dismiss {3}",
                    area.Size, window.Bounds, window.Primary.Bounds, window.Dismiss.Bounds);
                Capture(window, folder, "compact");
            }
        }
    }

    [STAThread] static int Main(string[] args) {
        try { return Run(args); }
        catch (Exception e) {
            Console.Error.WriteLine(e.GetType().Name + " " + e.Message + " " + e.StackTrace);
            return 1;
        }
    }

    static int Run(string[] args) {
        CheckInstallerContracts();
        CheckPayload();
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        string folder = args.Length == 1 ? args[0] : null;
        foreach (int percent in new[] { 100, 125, 150, 175, 200 }) CheckDpi(folder, percent);
        CheckWaitAndRetry(folder);
        CheckQuickLaunch(folder);
        CheckUserInstall(folder);
        CheckEnvironmentApproval(folder);
        UserRegistrationTests.Run();
        CheckResume(folder);
        CheckDeferredSetup(folder);
        int calls = 0;
        using (var window = Open(report => { calls++; return 0; })) {
            Capture(window, folder, "ready");
            CheckLayout(window);
            window.Dismiss.PerformClick();
            Check(!window.Visible && calls == 0 && window.Result == 1602, "cancel before install");
        }
        using (var release = new ManualResetEvent(false))
        using (var window = Open(report => {
            calls++;
            report("正在安装应用文件…");
            release.WaitOne(5000);
            return 1603;
        })) {
            window.Primary.PerformClick();
            Wait(() => window.Stage.Text == "正在安装应用文件…");
            window.Primary.PerformClick();
            window.Dismiss.PerformClick();
            window.Close();
            Check(window.Visible && calls == 1, "busy window must stay open");
            Capture(window, folder, "installing");
            release.Set();
            Wait(() => window.Result == 1603);
            Check(window.Visible && window.Stage.Text.Contains("1603"), "MSI error must stay visible");
            Check(window.Stage.PreferredSize.Width <= window.Stage.Width, "clipped installation error");
            Capture(window, folder, "error");
            window.Primary.PerformClick();
            Check(!window.Visible && calls == 1, "closing after failure must not rerun installation");
        }
        using (var window = Open(report => { throw new InvalidDataException("安装文件摘要不符。"); })) {
            window.Primary.PerformClick();
            Wait(() => window.Result == 1);
            Check(window.Stage.Text.Contains("摘要不符"), "unpack failure");
            Check(!window.Dismiss.Visible && Status(window, "安装说明").Text.Contains("重新下载"), "do not retry a damaged download");
        }
        using (var window = Open(report => 1638)) {
            window.Primary.PerformClick();
            Wait(() => window.Result == 1638);
            var hint = Status(window, "安装说明");
            Check(!window.Dismiss.Visible && hint.Text.Contains("版本"), "version conflict guidance");
            Check(hint.PreferredSize.Width <= hint.Width && window.Stage.PreferredSize.Width <= window.Stage.Width,
                "clipped version conflict guidance");
        }
        foreach (int code in new [] {0, 3010}) {
            using (var release = new ManualResetEvent(false))
            using (var window = Open(report => {
                report(Setup.Configuring);
                release.WaitOne(5000);
                return code;
            })) {
                window.Primary.PerformClick();
                Wait(() => window.Stage.Text == Setup.Configuring);
                Check(window.Visible && !window.Primary.Enabled && window.Primary.Text != "安装中…", "waiting for configuration");
                window.RefreshWait(TimeSpan.FromMinutes(5));
                Check(Status(window, "安装说明").Text.Contains("工作台设置"), "late wait hints must not replace setup guidance");
                if (code == 0) Capture(window, folder, "configure");
                release.Set();
                if (code == 3010) {
                    Wait(() => window.Primary.Enabled);
                    Check(window.Visible && window.Stage.Text.Contains("重启"), "reboot guidance");
                    window.Primary.PerformClick();
                }
                Wait(() => !window.Visible);
                Check(window.Result == code, "success exit code");
            }
        }
        Console.WriteLine("Bootstrap confirmation, single start, cancellation, busy close, failure and exit codes OK");
        return 0;
    }
}
