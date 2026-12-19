// Shared by the running desktop and the installer. This is an update eligibility
// check for the existing per-user install, never an authority for a new download.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

internal static class UpdateIdentity {
    const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\SCIAuto.Desktop";
    const string Family = "{07E68A26-09EB-4F98-9A5C-F52A23C622EC}";
    const string Maintenance = "SCIAutoMaintenance.exe";
    const string Index = "SCIAuto.installed.sha256";
    const string RegistrationError = "未确认当前用户的完整 EXE 安装登记，请用同版安装包修复。";
    const string FileError = "安装文件缺失、已更改或存在链接，请保留原件并用同版安装包核对。";
    const string ProfileError = "本地 Python 配置、应用版本或运行记录不一致，请在桌面重新配置环境。";
    const StringComparison Same = StringComparison.OrdinalIgnoreCase;

    [DllImport("msi.dll", CharSet=CharSet.Unicode)]
    static extern uint MsiEnumRelatedProducts(string family,uint reserved,uint index,StringBuilder code);

    static void Require(bool valid,string message) {
        if (!valid) throw new IOException(message);
    }

    // Do not expose arbitrary JSON, registration values or paths in update errors.
    static string Guard(Func<string> check) {
        try { return check(); }
        catch (IOException) { throw; }
        catch (Exception e) {
            throw new IOException("无法完整核实本机安装和配置，已停止自动更新。请检查文件和读取权限。",e);
        }
    }

    internal static string Interpreter(string stateDir) {
        using (var files=new Pinned()) {
            var profile=Json(files.Open(Path.Combine(stateDir,"setup-profile.json")));
            string exe=profile["venvPython"] as string;
            Require(LocalPath(exe) && LocalPath(profile["venvDir"] as string) &&
                String.Equals(Path.Combine((string)profile["venvDir"],"Scripts","python.exe"),exe,Same),ProfileError);
            return exe;
        }
    }

    internal static string Check(string root,string stateDir) {
        return Guard(() => {
            var local=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            var registration=new Dictionary<string,object>();
            using (var key=Registry.CurrentUser.OpenSubKey(Key,false)) {
                Require(key!=null && key.SubKeyCount==0,RegistrationError);
                foreach (string name in new[]{"SCIAutoOwner","InstallLocation","UninstallString","DisplayName",
                    "DisplayVersion","DisplayIcon","Publisher","NoModify","NoRepair","Files"}) {
                    var kind=name=="Files" ? RegistryValueKind.MultiString :
                        (name=="NoModify" || name=="NoRepair" ? RegistryValueKind.DWord : RegistryValueKind.String);
                    Require(key.GetValueKind(name)==kind,RegistrationError);
                    registration[name]=key.GetValue(name,null,RegistryValueOptions.DoNotExpandEnvironmentNames);
                }
                Require(!key.GetValueNames().Any(n=>n.Equals("PendingMigration",Same) ||
                    n.Equals("WindowsInstaller",Same)),RegistrationError);
            }
            return Verify(root,stateDir,local,registration,MsiEnumRelatedProducts(Family,0,0,new StringBuilder(39)));
        });
    }

    static bool LocalPath(string path) {
        return !String.IsNullOrEmpty(path) && !path.Any(Char.IsControl) &&
            Regex.IsMatch(path,@"\A[A-Za-z]:\\[^:]+\z") && Path.GetFullPath(path)==path;
    }

    // Tests supply a disposable registration snapshot. The production entry point
    // always obtains the known folder, current user and MSI state from Windows.
    internal static string Verify(string root,string stateDir,string local,
                                   Dictionary<string,object> registration,uint msiResult) {
        return Guard(() => {
            Require(msiResult==259,"检测到 MSI 安装或无法确认旧版登记，请在 Windows 已安装的应用中核对。");
            string app=Path.Combine(local,"Programs","SCIAuto");
            string state=Path.Combine(local,"SCIAuto","state");
            Require(LocalPath(local) && String.Equals(app,(root??"").TrimEnd('\\'),Same) &&
                String.Equals(state,(stateDir??"").TrimEnd('\\'),Same) &&
                new DriveInfo(Path.GetPathRoot(local)).DriveType==DriveType.Fixed,
                "一键更新仅适用于当前用户默认安装目录和默认状态目录。便携版请使用完整安装包。");
            string version=Registration(registration,app);
            using (var files=new Pinned()) {
                string[] rows=registration["Files"] as string[];
                Require(rows!=null && rows.Length>0 && rows.Length<=512,RegistrationError);
                VerifyMaintenance(files.Open(Path.Combine(app,Maintenance)),version,rows);
                var hashes=Payload(files,app,rows);
                var meta=Json(files.Open(Path.Combine(app,"components.json")));
                var profile=Json(files.Open(Path.Combine(state,"setup-profile.json")));
                Require(files.Open(Path.Combine(state,"reinstall-python.json"),true)==null,
                    "请先处理待确认的运行环境重建请求。");
                return Validate(files,app,state,hashes,version,meta,profile);
            }
        });
    }

    static string Registration(Dictionary<string,object> data,string root) {
        var expected=new Dictionary<string,object> {
            {"SCIAutoOwner","SCIAuto.Desktop.User.1"}, {"InstallLocation",root},
            {"UninstallString","\""+Path.Combine(root,Maintenance)+"\" --uninstall"},
            {"DisplayName","SCIAuto"}, {"Publisher","SCIAuto"},
            {"DisplayIcon","\""+Path.Combine(root,"SCIAuto.exe")+"\",0"},
            {"NoModify",1}, {"NoRepair",1}
        };
        Require(expected.All(pair=>data.ContainsKey(pair.Key) && pair.Value.Equals(data[pair.Key])) &&
                data.ContainsKey("Files") && !data.ContainsKey("PendingMigration") &&
                !data.ContainsKey("WindowsInstaller"),RegistrationError);
        string version=data["DisplayVersion"] as string;
        Version parsed;
        Require(Version.TryParse(version,out parsed) && parsed.Build>=0 &&
                parsed.ToString(3)==version,RegistrationError);
        return version;
    }

    static void VerifyMaintenance(FileStream input,string version,string[] rows) {
        // The maintenance EXE is not itself listed in Files. Read only embedded
        // managed metadata from the already checked handle, never run the EXE.
        Require(input.Length>0 && input.Length<=32*1024*1024,FileError);
        byte[] image=new BinaryReader(input).ReadBytes((int)input.Length);
        Require(image.Length==input.Length,FileError);
        // .NET Framework binds a reflection-only image once per assembly identity
        // per AppDomain. New releases reuse that identity even when their manifest
        // changes. Isolate each read and discard all bindings before publication.
        var type=typeof(MaintenanceReader);
        string host=type.Assembly.Location;
        var domain=AppDomain.CreateDomain("SCIAuto.Update.Manifest",null,new AppDomainSetup {
            ApplicationBase=Path.GetDirectoryName(host), DisallowCodeDownload=true
        });
        try {
            // The updater may be a renamed bootstrap EXE. Resolve our own reader
            // by its actual host file, never by a path from the installed index.
            var reader=(MaintenanceReader)domain.CreateInstanceFromAndUnwrap(host,type.FullName);
            reader.Verify(image,version,rows);
        } finally { AppDomain.Unload(domain); }
    }

    internal sealed class MaintenanceReader : MarshalByRefObject {
        public MaintenanceReader() { }
        public void Verify(byte[] image,string version,string[] rows) {
            CheckManifest(Assembly.ReflectionOnlyLoad(image),version,rows);
        }
    }

    static void CheckManifest(Assembly assembly,string version,string[] rows) {
        var info=assembly.GetManifestResourceInfo(Index);
        Require(assembly.GetName().Name=="SCIAutoMaintenance" &&
            assembly.GetName().Version.ToString()==version+".0" && info!=null &&
            (info.ResourceLocation & ResourceLocation.Embedded)!=0 && info.FileName==null,RegistrationError);
        using (var stream=assembly.GetManifestResourceStream(Index)) {
            Require(stream!=null && stream.Length<=1024*1024,RegistrationError);
            using (var reader=new StreamReader(stream,new UTF8Encoding(false,true)))
                Require(rows.SequenceEqual(reader.ReadToEnd().Split(new[]{'\r','\n'},
                    StringSplitOptions.RemoveEmptyEntries)),RegistrationError);
        }
    }

    static Dictionary<string,string> Payload(Pinned files,string app,string[] rows) {
        var hashes=new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
        using (var hash=SHA256.Create()) {
            foreach (string row in rows) {
                Require(row!=null && row.Length<320 && Regex.IsMatch(row,@"\A[0-9a-f]{64}  [a-zA-Z0-9._/-]+\z"),FileError);
                string name=row.Substring(66);
                Require(!hashes.ContainsKey(name) && name.Split('/').All(part=>part.Length>0 &&
                    !part.EndsWith(".",StringComparison.Ordinal) && !Regex.IsMatch(part,
                    @"\A(?:CON|NUL|PRN|AUX|COM[1-9]|LPT[1-9])(?:\.|\z)",RegexOptions.IgnoreCase)),FileError);
                var input=files.Open(Path.Combine(app,name.Replace('/','\\')));
                string expected=row.Substring(0,64);
                if (name!="desktop.env") {
                    Require(input.Length<=1024L*1024*1024 &&
                        BitConverter.ToString(hash.ComputeHash(input)).Replace("-","").ToLowerInvariant()==expected,FileError);
                }
                hashes.Add(name,expected);
            }
        }
        Require(new[]{"SCIAuto.exe","components.json","local_setup.py","desktop.env","install_runtime.py"}
            .All(hashes.ContainsKey),RegistrationError);
        return hashes;
    }

    static string Validate(Pinned files,string app,string state,Dictionary<string,string> hashes,
        string version,Dictionary<string,object> meta,Dictionary<string,object> profile) {
        string commit=meta["applicationCommit"] as string, wheel="sciauto-"+version+"-py3-none-any.whl";
        var modes=meta["supportedModes"] as object[];
        Require(modes!=null && modes.Contains("local-python"),ProfileError);
        Require(Regex.IsMatch(commit??"", @"\A[0-9a-f]{40}\z") && commit.Trim('0').Length>0 &&
            version.Equals(meta["version"]) && wheel.Equals(meta["wheel"]) &&
            hashes.ContainsKey(wheel) && hashes[wheel].Equals(meta["wheelSHA256"]) &&
            meta["wheelBytes"] is int && (int)meta["wheelBytes"]>0 &&
            files.Open(Path.Combine(app,wheel)).Length==(int)meta["wheelBytes"] &&
            hashes["local_setup.py"].Equals(meta["localSetupSHA256"]) && Equals(meta["schemaVersion"],2) &&
            "local-self-configuring".Equals(meta["installerMode"]),FileError);
        Require(Equals(profile["schemaVersion"],1) && "local-python".Equals(profile["mode"]) &&
            new[]{"version","applicationCommit","wheelSHA256"}.All(k=>meta[k].Equals(profile[k])) &&
            profile["port"] is int && (int)profile["port"]>0 && (int)profile["port"]<=65535,ProfileError);
        var env=profile["venvDir"] as string;
        Require(LocalPath(env) && LocalPath(profile["basePython"] as string) &&
            String.Equals(Path.Combine(env,"Scripts","python.exe"),profile["venvPython"] as string,Same) &&
            !String.IsNullOrWhiteSpace(profile["projectsDir"] as string),ProfileError);
        // A running server has a record. The installer rechecks after the server
        // has stopped, when that record is normally absent. Never walk projects.
        var record=files.Open(Path.Combine(state,"local-server.json"),true);
        if (record!=null) {
            var live=Json(record);
            Require(new[]{"port","venvPython","projectsDir","wheelSHA256"}.All(k=>profile[k].Equals(live[k])),
                ProfileError);
        }
        return commit;
    }

    static Dictionary<string,object> Json(FileStream file) {
        Require(file.Length>0 && file.Length<=1024*1024,ProfileError);
        file.Position=0;
        string text=new UTF8Encoding(false,true).GetString(new BinaryReader(file).ReadBytes((int)file.Length));
        var json=new JavaScriptSerializer { RecursionLimit=32 };
        var data=json.DeserializeObject(text) as Dictionary<string,object>;
        Require(data!=null,ProfileError);
        // JavaScriptSerializer silently accepts duplicate object keys. Reject
        // ambiguous top-level fields, including escaped spellings of a key.
        int depth=0;
        var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (Match token in Regex.Matches(text, @"""(?:[^""\\]|\\.)*""|[{}\[\]:]")) {
            char c=token.Value[0];
            if (c=='{' || c=='[') ++depth;
            if (c=='}' || c==']') --depth;
            if (depth!=1 || c!='"') continue;
            int next=token.Index+token.Length;
            while (next<text.Length && Char.IsWhiteSpace(text[next])) ++next;
            if (next<text.Length && text[next]==':')
                Require(seen.Add(json.Deserialize<string>(token.Value)),ProfileError);
        }
        Require(seen.Count==data.Count,ProfileError);
        return data;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct Info {
        internal uint Attributes, CreatedLow, CreatedHigh, ReadLow, ReadHigh,
            WrittenLow, WrittenHigh, Volume, SizeHigh, SizeLow, Links, IdHigh, IdLow;
    }

    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
    static extern SafeFileHandle CreateFile(string path,uint access,FileShare share,
        IntPtr security,uint mode,uint flags,IntPtr template);
    [DllImport("kernel32.dll")]
    static extern bool GetFileInformationByHandle(SafeFileHandle file,out Info info);
    [DllImport("kernel32.dll")]
    static extern bool GetFileInformationByHandleEx(SafeFileHandle file,int kind,[Out] byte[] data,int size);

    // No delete sharing. Hold each ancestor open before descending and keep the
    // same file handles from type and link checks through digest and JSON reads.
    sealed class Pinned : IDisposable {
        readonly Dictionary<string,SafeFileHandle> directories=
            new Dictionary<string,SafeFileHandle>(StringComparer.OrdinalIgnoreCase);
        readonly Dictionary<string,FileStream> opened=
            new Dictionary<string,FileStream>(StringComparer.OrdinalIgnoreCase);

        void Pin(string path) {
            if (directories.ContainsKey(path)) return;
            string parent=Path.GetDirectoryName(path);
            if (parent!=null) Pin(parent);
            var dir=CreateFile(path,0x80U,FileShare.ReadWrite,IntPtr.Zero,3,0x02200000U,IntPtr.Zero);
            directories.Add(path,dir);
            Info info;
            Require(!dir.IsInvalid && GetFileInformationByHandle(dir,out info) &&
                (info.Attributes & 0x1410)==0x10,FileError);
        }

        internal FileStream Open(string path,bool optional=false) {
            FileStream file;
            if (opened.TryGetValue(path,out file)) return file;
            Pin(Path.GetDirectoryName(path));
            var handle=CreateFile(path,0x80000000U,FileShare.Read,IntPtr.Zero,3,0x00200000U,IntPtr.Zero);
            try {
                if (handle.IsInvalid && optional && Marshal.GetLastWin32Error()==2) {
                    handle.Dispose();
                    return null;
                }
                Info info;
                var data=new byte[1024];
                Require(!handle.IsInvalid && GetFileInformationByHandle(handle,out info) &&
                    info.Links==1 && (info.Attributes & 0x1410)==0 &&
                    GetFileInformationByHandleEx(handle,7,data,data.Length) &&
                    BitConverter.ToInt32(data,0)==0 && BitConverter.ToInt32(data,4)==14 &&
                    Encoding.Unicode.GetString(data,24,14)=="::$DATA",FileError);
                file=new FileStream(handle,FileAccess.Read);
                opened.Add(path,file);
                return file;
            } catch { handle.Dispose(); throw; }
        }

        public void Dispose() {
            foreach (var file in opened.Values) file.Dispose();
            foreach (var dir in directories.Values) dir.Dispose();
        }
    }
}
