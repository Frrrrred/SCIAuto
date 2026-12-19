using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Windows.Forms;

internal static class ScienceComponentsDialogTest {
    [STAThread] static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        Control.CheckForIllegalCrossThreadCalls = true;
        try {
            Desktop.TestScienceComponents(args[0], args[1], args[2], args[3]);
            Console.WriteLine("PASS");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine(ex);
            return 1;
        }
    }
}

internal static partial class Desktop {
    static void AssertScience(bool condition, string failure) {
        if (!condition) throw new Exception(failure);
    }

    static void CaptureScience(Form form, string file) {
        using (var image = new System.Drawing.Bitmap(form.Width, form.Height)) {
            form.DrawToBitmap(image, new System.Drawing.Rectangle(System.Drawing.Point.Empty, form.Size));
            image.Save(Path.Combine(root, file), System.Drawing.Imaging.ImageFormat.Png);
        }
    }

    static bool ReadableDisabledAction(Control button) {
        using (var bitmap = new System.Drawing.Bitmap(button.Width, button.Height)) {
            button.DrawToBitmap(bitmap, button.ClientRectangle);
            for (int x = 5; x < bitmap.Width - 5; ++x)
                for (int y = 4; y < bitmap.Height - 4; ++y)
                    if (bitmap.GetPixel(x, y).GetBrightness() > .48) return true;
        }
        return false;
    }

    internal static void TestScienceComponents(string python, string productionHelper, string kit, string verification) {
        string id;
        var msg = new Dictionary<string, object> {
            { "type", "configure-environment" }, { "reqId", "1" }, { "id", "science-components" }
        };
        AssertScience(TryEnvironmentTarget(msg, out id) && id == "science-components", "Cannot open the native dialog");
        foreach (string key in new[] { "bundle", "sha256", "python", "path", "action", "trusted", "verificationFile", "lockFile", "lockSha256" }) {
            msg[key] = "web";
            AssertScience(!TryEnvironmentTarget(msg, out id), "Web supplied native option " + key);
            msg.Remove(key);
        }
        msg["type"] = "install-dependency";
        AssertScience(!TryEnvironmentTarget(msg, out id), "Web requested unattended setup");

        root = AppDomain.CurrentDomain.BaseDirectory;
        foreach (var dpi in new[] { 96f, 120f, 144f, 192f }) {
            using (var layout = new ScienceDialog(dpi: dpi, available: new System.Drawing.Size(1920, 1040))) {
                float factor = Math.Min(dpi / 96f, 976f / 606f);
                AssertScience(layout.ClientSize.Width == (int)Math.Round(638 * factor) &&
                              layout.ClientSize.Height == (int)Math.Round(606 * factor),
                              "Fractional scaling lost at DPI " + dpi + " " + layout.ClientSize);
                foreach (Control button in layout.Controls.OfType<Button>()) {
                    AssertScience(layout.ClientRectangle.Contains(button.Bounds) &&
                                  TextRenderer.MeasureText(button.Text, button.Font).Width + 12 <= button.Width,
                                  "Clipped " + button.Name + " at DPI " + dpi);
                }
            }
        }
        stateDir = Path.Combine(root, "独立 state");
        string source = Path.Combine(root, "科研 & 组件");
        Directory.CreateDirectory(source);
        WriteJson(Path.Combine(stateDir, "setup-profile.json"), new { mode = "local-python", basePython = python });
        string script = Path.Combine(root, "science_bundle.py");
        string historical = ManagedPython.Executable(stateDir);
        string marker = Path.Combine(Path.GetDirectoryName(historical), "Lib", "venv", "__init__.py");
        Directory.CreateDirectory(Path.GetDirectoryName(marker));
        File.WriteAllText(marker, "");
        File.WriteAllText(historical, "historical runtime");
        AssertScience(SciencePython() == Path.GetFullPath(python), "Historical managed Python shadowed saved base");
        File.Copy(productionHelper, script);
        WriteJson(Path.Combine(root, "components.json"), new { scienceBundleSHA256 = Digest(script) });
        var empty = RunScience("status", null, null, new Progress<string>());
        AssertScience(empty.status == "missing" && !empty.installed && !empty.active, "Unexpected fresh status");
        if (verification == "builtin") {
            var official = RunScience("verify", kit, null, new Progress<string>());
            AssertScience(official.trustSource == "builtin" && official.packages == 45 && official.notebook,
                          "Packaged kit did not match the built-in manifest");
        } else {
            bool refused = false;
            try { RunScience("verify", kit, null, new Progress<string>()); }
            catch (IOException ex) { refused = ex.Message.Contains("校验文件"); }
            AssertScience(refused, "Helper trusted a neighboring file");
            var custom = RunScience("verify", kit, null, new Progress<string>(), verification);
            AssertScience(custom.trustSource == "file" && custom.packages == 4 && !custom.notebook,
                          "Native verification rejected exported custom kit");
            string exported = Path.Combine(root, "受管依赖.json");
            var local = RunScience("compare-lock", null, null, new Progress<string>(), null, exported);
            AssertScience(!local.ExactBundle && local.bundleMatch == "missing" && local.candidateMatch == "missing",
                          "Read-only comparison unexpectedly authorized installation");
            var match = RunScience("compare-lock", kit, null, new Progress<string>(), verification, exported);
            AssertScience(match.ExactBundle && match.bundleSha256 == custom.sha256 && match.lockSha256 == Digest(exported)
                          && match.trustSource == "file", "Python and native comparison receipts disagree");
        }
        File.WriteAllText(Path.Combine(stateDir,"previous"), "older");
        File.WriteAllText(script, @"import hashlib, json, pathlib, sys
assert sys.flags.isolated and sys.flags.utf8_mode and sys.argv[1]=='desktop'
action = sys.argv[2]
def option(k): return sys.argv[sys.argv.index(k)+1]
state = pathlib.Path(option('--state'))
installed, active = state/'installed', state/'selected'
previous = state/'previous'
def identity():
    return 'env-' + ('d' if (state/'reproduced').exists() else 'c')*16 if installed.exists() else ''
if action in ('check','activate','export-lock'):
    assert option('--expected-candidate-id') == identity()
    if (state/'changed-id').exists():
        print(json.dumps(dict(ok=False,action=action,status='broken',message='候选已变化，请刷新')))
        sys.exit(1)
if action in ('verify','import','reproduce') or (action=='compare-lock' and '--bundle' in sys.argv):
    assert pathlib.Path(option('--bundle')).name=='科研 & 组件'
    assert '--sha256' not in sys.argv
    if '--verification-file' in sys.argv:
        trusted = pathlib.Path(option('--verification-file')).read_bytes()==b'trusted'
    else:
        trusted = not (state/'custom').exists()
    if not trusted:
        print(json.dumps(dict(ok=False,action=action,status='broken',message='请选择独立校验文件')))
        sys.exit(1)
if action=='verify': assert '--expected-sha256' not in sys.argv
if action=='import': assert option('--expected-sha256')=='a'*64
if action in ('check','activate'):
    assert option('--sha256')=='a'*64
assert ('--trusted-wheels' in sys.argv)==(action in ('import','reproduce'))
extra = {}
if action in ('export-lock','compare-lock','reproduce'):
    lock = pathlib.Path(option('--lock-file'))
    assert lock.name=='清单 & reproduction.json'
    if action=='export-lock':
        assert option('--sha256')=='a'*64 and not lock.exists()
        lock.write_bytes(b'exact')
    actual = hashlib.sha256(lock.read_bytes()).hexdigest()
    with_kit = '--bundle' in sys.argv
    same = lock.read_bytes()==b'exact'
    compatible = not (state/'incompatible').exists()
    extra.update(lockSha256=actual, bundleSha256='a'*64 if with_kit else '',compatible=compatible,
                 profile=dict(python='3.12',platform='win-amd64',implementation='cpython',abi='cp312'),
                 activeMatch='different',candidateMatch='match' if installed.exists() else 'missing',
                 bundleMatch=('match' if same else 'different') if with_kit else 'missing',
                 activeDiff=dict(missing=1,extra=2,version=3,artifact=4),canReproduce=with_kit and same and compatible)
    if action=='reproduce':
        if option('--expected-lock-sha256')!=actual or option('--expected-sha256')!='a'*64:
            print(json.dumps(dict(ok=False,action=action,status='broken',message='依赖清单已变化')))
            sys.exit(1)
        assert same and with_kit and '--verification-file' in sys.argv
        if (state/'bad-receipt').exists():
            extra['bundleSha256']='c'*64
        else:
            (state/'reproduced').touch()
            installed.touch()
if action=='import': installed.touch()
if action=='activate':
    previous.unlink()
    active.touch()
if action=='reset': active.unlink()
if action=='check':
    if (state/'fail-check').exists():
        print(json.dumps(dict(ok=False,action=action,status='broken',message='测试复核失败')))
        sys.exit(1)
    (state/'checked').touch()
print('PROGRESS 测试中',file=sys.stderr)
print(json.dumps(dict(ok=True,action=action,status='active' if active.exists() else 'ready' if installed.exists() else 'missing',
    installed=installed.exists(),active=active.exists() or previous.exists(),selected=active.exists(),overridden=False,sha256='a'*64,
    candidateId=identity(),candidateSha256='a'*64 if installed.exists() else '',activeSha256='a'*64 if active.exists() else 'b'*64 if previous.exists() else '',
    trustSource='file' if '--verification-file' in sys.argv else 'builtin',
    activeName='科研环境 2026-12-19 18:00:00' if active.exists() else '科研环境 2026-12-19 16:00:00',
    candidateName='科研环境 2026-12-19 18:00:00',packages=45,notebook=True,message='',**extra)))");
        WriteJson(Path.Combine(root, "components.json"), new { scienceBundleSHA256 = Digest(script) });
        string chosen = source;
        string proof = source + ".science-trust.json";
        string dependency = Path.Combine(root, "清单 & reproduction.json");
        string destination = dependency;
        string reproduced = Path.Combine(stateDir, "reproduced");
        File.WriteAllText(proof, "trusted");
        bool confirm = false;
        var confirmations = new List<string>();
        using (var form = new ScienceDialog(() => chosen, text => { confirmations.Add(text); return confirm; },
                                            144, new System.Drawing.Size(1514, 730), () => proof, () => destination, () => dependency)) {
            AssertScience(form.Controls.Find("sha", true).Length == 0 &&
                          form.Controls.OfType<TextBox>().All(field => field.ReadOnly),
                          "Native science setup still requests manual hashes");
            form.ShowInTaskbar = false;
            form.Opacity = 0;
            form.Show();
            Func<string, Control> control = key => form.Controls.Find(key, true).Single();
            Action wait = () => {
                DateTime deadline = DateTime.UtcNow.AddSeconds(12);
                do {
                    Application.DoEvents();
                    if (control("finish").Enabled) return;
                    System.Threading.Thread.Sleep(10);
                } while (DateTime.UtcNow < deadline);
                throw new Exception("Stuck at " + control("feedback").Text);
            };
            Action<string> click = key => {
                AssertScience(control(key).Enabled, key + " disabled. " + control("feedback").Text);
                ((Button)control(key)).PerformClick();
                wait();
            };
            wait();
            AssertScience(new[] { "exportLock", "compareLock", "reproduce", "lockStatus" }.All(k =>
                form.Controls.Find(k, true).Length == 1), "Native dependency reproduction controls missing");
            AssertScience(!control("exportLock").Enabled && !control("reproduce").Enabled && control("compareLock").Enabled,
                          "New setup cannot inspect a dependency file or can write without a comparison");
            AssertScience(form.Height <= 730 && form.Width <= 1514, "150% window exceeds available display");
            foreach (string key in new[] { "title", "hint", "pathLabel", "proofLabel", "pick", "pickProof", "verify", "import", "check", "activate", "reset",
                                           "exportLock", "compareLock", "reproduce", "lockHint", "lockStatus" }) {
                var item = control(key);
                var size = TextRenderer.MeasureText(item.Text, item.Font);
                AssertScience(size.Width + (item is Button ? 12 : 0) <= item.Width && size.Height <= item.Height,
                              "150% clipped " + key);
            }
            AssertScience(!control("import").Enabled && !control("activate").Enabled, "Unverified actions available");
            if (!SystemInformation.HighContrast)
                AssertScience(ReadableDisabledAction(control("activate")), "Unreadable disabled action in dark theme");
            chosen = @"\\invalid\share";
            click("pick");
            AssertScience(control("bundle").Text == "", "Network path accepted");
            chosen = source;
            click("pick");
            AssertScience(control("import").Enabled && form.Result == SetupResult.Opened && control("feedback").Text.Contains("内置"),
                          "No validation receipt. " + control("feedback").Text);
            click("import");
            AssertScience(confirmations.Count == 1 && confirmations[0].Contains("45") &&
                          !File.Exists(Path.Combine(stateDir, "installed")), "Import without informed consent");
            File.WriteAllText(Path.Combine(stateDir, "custom"), "fixture");
            click("pick");
            AssertScience(!control("import").Enabled && control("feedback").Text.Contains("独立校验文件"),
                          "A neighboring file was silently trusted");
            proof = Path.Combine(source, "inside.science-trust.json");
            File.WriteAllText(proof, "trusted");
            click("pickProof");
            AssertScience(!control("import").Enabled, "Proof inside component package was accepted");
            proof = source + ".science-trust.json";
            click("pickProof");
            AssertScience(control("import").Enabled && control("feedback").Text.Contains("独立校验文件"),
                          "Independent proof did not verify the selected package");
            confirm = true;
            File.WriteAllText(proof, "changed");
            click("import");
            AssertScience(!control("import").Enabled && !File.Exists(Path.Combine(stateDir, "installed")),
                          "Changed verification file permitted an import");
            File.WriteAllText(proof, "trusted");
            click("verify");
            click("import");
            AssertScience(form.Result == SetupResult.Installed && !File.Exists(Path.Combine(stateDir,"selected")),
                          "Import changed current selection");
            AssertScience(control("feedback").Text.Contains("导入"), "Missing import receipt");
            click("check");
            AssertScience(File.Exists(Path.Combine(stateDir,"checked")), "No recheck");
            AssertScience(control("check").Text.Contains("候选") && control("selection").Text.Contains("16:00:00") &&
                          control("contents").Text.Contains("18:00:00") && control("feedback").Text.Contains("候选"),
                          "Review did not separate the selected and candidate environments");
            destination = Path.Combine(stateDir, "bad.json");
            click("exportLock");
            AssertScience(!File.Exists(destination) && control("feedback").Text.Contains("目录外"), "Export into internal state");
            destination = dependency;
            click("exportLock");
            AssertScience(form.Result == SetupResult.Exported && File.ReadAllText(dependency) == "exact" && control("feedback").Text.Contains("导出"),
                          "No exported dependency file");
            File.WriteAllText(dependency, "different");
            click("exportLock");
            AssertScience(File.ReadAllText(dependency) == "different" && control("feedback").Text.Contains("已存在"),
                          "Existing export overwritten");
            click("compareLock");
            AssertScience(form.Result == SetupResult.Compared && !control("reproduce").Enabled && control("lockStatus").Text.Contains("不一致") &&
                          control("feedback").Text.Contains("版本 3"), "Mismatch was hidden or allowed");
            File.WriteAllText(dependency, "exact");
            string incompatible = Path.Combine(stateDir, "incompatible");
            File.WriteAllText(incompatible, "fixture");
            click("compareLock");
            AssertScience(!control("reproduce").Enabled && control("lockStatus").Text.Contains("不兼容") &&
                          control("feedback").Text.Contains("3.12") && control("feedback").Text.Contains("win-amd64"),
                          "Incompatible platform allowed or no target platform guidance");
            File.Delete(incompatible);
            click("compareLock");
            AssertScience(control("reproduce").Enabled && control("lockStatus").Text.Contains("离线包 一致"),
                          "Exact kit not recognized. " + control("feedback").Text);
            CaptureScience(form, "dependencies-compared.png");
            click("verify");
            AssertScience(!control("reproduce").Enabled, "Prior comparison reused after source change");
            click("compareLock");
            confirm = false;
            click("reproduce");
            AssertScience(!File.Exists(reproduced) && confirmations.Last().Contains("当前用户") &&
                          confirmations.Last().Contains("不自动选用"), "Missing explicit reproduction consent");
            confirm = true;
            File.WriteAllText(dependency, "changed");
            click("reproduce");
            AssertScience(!File.Exists(reproduced) && !control("reproduce").Enabled &&
                          control("feedback").Text.Contains("已变化"), "Changed dependencies not rejected");
            File.WriteAllText(dependency, "exact");
            string bad = Path.Combine(stateDir, "bad-receipt");
            File.WriteAllText(bad, "fixture");
            click("compareLock");
            click("reproduce");
            AssertScience(!File.Exists(reproduced) && !control("reproduce").Enabled &&
                          control("feedback").Text.Contains("回执"), "Mismatched reproduction receipt trusted");
            File.Delete(bad);
            click("compareLock");
            click("reproduce");
            AssertScience(form.Result == SetupResult.Installed && File.Exists(reproduced) &&
                          !control("reproduce").Enabled && control("feedback").Text.Contains("复现") &&
                          File.Exists(Path.Combine(stateDir, "previous")) && control("selection").Text.Contains("16:00:00") &&
                          !File.Exists(Path.Combine(stateDir, "selected")), "Reproduction changed selection or gave no receipt");
            foreach (string key in new[] { "selection", "contents", "hint", "check", "activate", "reset" }) {
                var item = control(key);
                AssertScience(TextRenderer.MeasureText(item.Text, item.Font).Width <= item.Width, "Truncated " + key);
            }
            string replaced = Path.Combine(stateDir, "changed-id");
            File.WriteAllText(replaced, "fixture");
            click("activate");
            AssertScience(!File.Exists(Path.Combine(stateDir, "selected")) && control("feedback").Text.Contains("已变化"),
                          "A replacement candidate with the same package content was selected");
            File.Delete(replaced);
            click("refresh");
            click("activate");
            foreach (string text in confirmations.Concat(form.Controls.Cast<Control>().Select(c => c.Text))) {
                AssertScience(!text.Contains("SHA") && !text.Contains("哈希") && !text.Contains("摘要") &&
                              !text.Contains("aaaaaaaa") && !text.Contains("bbbbbbbb"), "Digest leaked into UI");
            }
            AssertScience(form.Result == SetupResult.Saved && File.Exists(Path.Combine(stateDir,"selected")),
                          "Selection not persisted");
            CaptureScience(form, "science-dialog.png");
            File.WriteAllText(Path.Combine(stateDir,"fail-check"), "fixture");
            click("check");
            AssertScience(control("feedback").Text.Contains("测试复核失败") && control("reset").Enabled &&
                          control("check").Enabled && !control("selection").Text.Contains("已启用"),
                          "Failed check left a stale active badge or blocked recovery");
            click("reset");
            AssertScience(!File.Exists(Path.Combine(stateDir,"selected")) && File.Exists(Path.Combine(stateDir,"installed")),
                          "Switching back changed installed environment");
            File.AppendAllText(script, "\nraise Exception('stale helper')");
            click("activate");
            AssertScience(control("feedback").Text.Contains("校验失败") && !File.Exists(Path.Combine(stateDir,"selected")),
                          "Tampered helper not blocked");
            ((Button)control("finish")).PerformClick();
            AssertScience(form.IsDisposed, "Close did not finish the native operation");
        }
    }
}
