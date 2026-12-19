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
using Map = System.Collections.Generic.Dictionary<string,object>;

internal static class UpdateIdentity {
    const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\SCIAuto.Desktop";
    const string Family = "{07E68A26-09EB-4F98-9A5C-F52A23C622EC}";
    const string Maintenance = "SCIAutoMaintenance.exe";
    const string Index = "SCIAuto.installed.sha256";
    const string RegistrationError = "未确认当前用户的完整 EXE 安装登记，请用同版安装包修复。";
    const string FileError = "安装文件缺失、已更改或存在链接，请保留原件并用同版安装包核对。";
    const string ProfileError = "本地配置、应用版本或运行记录不一致，请在桌面重新配置环境。";
    const string DockerError = "Docker 环境尚未验收，或与正式安装的配置不一致。请先在桌面核对环境。";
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
            Require(Mode(profile)=="local-python",ProfileError);
            string exe=profile["venvPython"] as string;
            Require(LocalPath(exe) && LocalPath(profile["venvDir"] as string) &&
                String.Equals(Path.Combine((string)profile["venvDir"],"Scripts","python.exe"),exe,Same),ProfileError);
            return exe;
        }
    }

    static string Mode(Map profile) {
        string mode=profile["mode"] as string;
        Require(Equals(profile["schemaVersion"],1) && (mode=="local-python" || mode=="local-docker"),ProfileError);
        var foreign=mode=="local-docker" ? new[]{"basePython","venvDir","venvPython","installedRecordSHA256"} :
            new[]{"roles","imageTags","imagesBuilt","composeSHA256","composeFile"};
        Require(!foreign.Any(profile.ContainsKey),ProfileError);
        return mode;
    }

    // Only dispatch after Check. An unreadable or ambiguous profile cannot select the Python path.
    internal static bool IsDocker(string stateDir) {
        return Guard(()=>{
            Require(LocalPath(stateDir) && new DriveInfo(Path.GetPathRoot(stateDir)).DriveType==DriveType.Fixed,
                ProfileError);
            using (var files=new Pinned())
                return Mode(Json(files.Open(Path.Combine(stateDir,"setup-profile.json"))));
        })=="local-docker";
    }

    internal static string Check(string root,string stateDir) {
        return Registered(root,stateDir,null);
    }

    // Called only after the rejected candidate has stopped and the original
    // Docker configuration, volumes and image references have been verified.
    internal static void CheckDockerRollback(string root,string stateDir,string prior) {
        Require(!String.IsNullOrEmpty(prior) && Registered(root,stateDir,prior)==prior,RegistrationError);
    }

    static string Registered(string root,string stateDir,string rollbackCommit) {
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
            return Verify(root,stateDir,local,registration,MsiEnumRelatedProducts(Family,0,0,new StringBuilder(39)),
                          rollbackCommit);
        });
    }

    static bool LocalPath(string path) {
        return !String.IsNullOrEmpty(path) && !path.Any(Char.IsControl) &&
            Regex.IsMatch(path,@"\A[A-Za-z]:\\[^:]+\z") && Path.GetFullPath(path)==path;
    }

    // Tests supply a disposable registration snapshot. The production entry point
    // always obtains the known folder, current user and MSI state from Windows.
    internal static string Verify(string root,string stateDir,string local,
                                   Dictionary<string,object> registration,uint msiResult,string rollbackCommit=null) {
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
                if (rollbackCommit!=null)
                    Require(rollbackCommit.Equals(meta["applicationCommit"]) && Mode(profile)=="local-docker",ProfileError);
                return Validate(files,app,state,hashes,version,meta,profile,rollbackCommit!=null);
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
        string version,Dictionary<string,object> meta,Dictionary<string,object> profile,bool rollback) {
        string commit=meta["applicationCommit"] as string, wheel="sciauto-"+version+"-py3-none-any.whl";
        var modes=meta["supportedModes"] as object[];
        var mode=Mode(profile);
        Require(modes!=null && modes.Contains(mode),ProfileError);
        Require(Regex.IsMatch(commit??"", @"\A[0-9a-f]{40}\z") && commit.Trim('0').Length>0 &&
            version.Equals(meta["version"]) && wheel.Equals(meta["wheel"]) &&
            hashes.ContainsKey(wheel) && hashes[wheel].Equals(meta["wheelSHA256"]) &&
            meta["wheelBytes"] is int && (int)meta["wheelBytes"]>0 &&
            files.Open(Path.Combine(app,wheel)).Length==(int)meta["wheelBytes"] &&
            hashes["local_setup.py"].Equals(meta["localSetupSHA256"]) && Equals(meta["schemaVersion"],2) &&
            "local-self-configuring".Equals(meta["installerMode"]),FileError);
        Require(new[]{"version","applicationCommit","wheelSHA256"}.All(k=>meta[k].Equals(profile[k])) &&
            profile["port"] is int && (int)profile["port"]>0 && (int)profile["port"]<=65535,ProfileError);
        if (mode=="local-docker") {
            Docker(files,app,state,hashes,version,meta,profile,rollback);
            return commit;
        }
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

    static readonly string[] Roles={"workbench","paper","science","typesetter"};
    static string Suffix(string role) {
        return role=="science" ? "science-runner" : role=="paper" ? "paper-mcp" : role;
    }

    static string[] SelectedRoles(Map meta,Map profile,Dictionary<string,string> hashes,string version) {
        var roles=profile["roles"] as object[];
        var specs=meta["roles"] as Map;
        var tags=profile["imageTags"] as Map;
        Require(roles!=null && roles.Contains("workbench") && roles.SequenceEqual(Roles.Where(roles.Contains)) &&
            tags!=null && tags.Count==roles.Length && specs!=null && specs.Count==Roles.Length,DockerError);
        foreach (var role in Roles) {
            string name="docker-recipe/Dockerfile."+role, tag="local/sciauto-"+Suffix(role)+":"+version;
            var spec=specs[role] as Map;
            Require(spec!=null && name.Equals(spec["dockerfile"]) && tag.Equals(spec["localTag"]) &&
                Equals(spec["required"],role=="workbench") && hashes[name].Equals(spec["dockerfileSHA256"]) &&
                Regex.IsMatch(spec["inputSHA256"] as string??"",@"\A(?!0{64}\z)[a-f0-9]{64}\z"),DockerError);
            if (roles.Contains(role)) Require(tag.Equals(tags[role]),DockerError);
        }
        return roles.Cast<string>().ToArray();
    }

    static void Docker(Pinned files,string app,string state,Dictionary<string,string> hashes,
                       string version,Map meta,Map profile,bool rollback) {
        Require("linux/amd64".Equals(meta["platform"]) && Equals(false,meta["cloudRegistryDependency"]) &&
            hashes["install_runtime.py"].Equals(meta["installRuntimeSHA256"]) &&
            hashes["installation_check.py"].Equals(meta["installationCheckSHA256"]) &&
            hashes[".dockerignore"].Equals(meta["dockerignoreSHA256"]),DockerError);
        string path=Path.Combine(state,"compose.active.json");
        int port=(int)profile["port"];
        Require(port>=1024 && LocalPath(profile["projectsDir"] as string) && Equals(profile["imagesBuilt"],true) &&
            new[]{"official","tuna","ustc"}.Contains(profile["mirror"] as string) &&
            String.Equals(path,profile["composeFile"] as string,Same) && "".Equals(profile["localDistDir"]) &&
            !profile.ContainsKey("pendingCompose") && !profile.ContainsKey("pendingAcceptance") &&
            files.Open(path+".lock",true)==null && files.Open(Path.Combine(state,"local-server.json"),true)==null,
            DockerError);
        string supplied=Environment.GetEnvironmentVariable("SCIAUTO_WEB_PORT");
        Require((String.IsNullOrEmpty(supplied) || supplied==port.ToString()) &&
            new[]{"SCIAUTO_DIST_DIR","SCIAUTO_GATEWAY_URL","SCIAUTO_PYTHON","COMPOSE_FILE","COMPOSE_ENV_FILES"}
                .All(k=>String.IsNullOrEmpty(Environment.GetEnvironmentVariable(k))),DockerError);
        var roles=SelectedRoles(meta,profile,hashes,version);
        var compose=files.Open(path);
        var env=files.Open(Path.Combine(app,"desktop.env"));
        Require(compose.Length>0 && compose.Length<=1024*1024 && env.Length<=4096,DockerError);
        using (var sha=SHA256.Create()) {
            Func<FileStream,string> hash=f=>BitConverter.ToString(sha.ComputeHash(f)).Replace("-","").ToLowerInvariant();
            Require(hash(compose).Equals(profile["composeSHA256"]) && hash(env)==hashes["desktop.env"],DockerError);
        }
        string pair=profile["hostPairDir"] as string;
        Require(pair!=null && (pair=="" || String.Equals(pair,Path.Combine(state,"host-pair"),Same)),DockerError);
        if (profile.ContainsKey("requireHostPair"))
            Require(profile["requireHostPair"] is bool && (!(bool)profile["requireHostPair"] || pair!=""),DockerError);
        if (pair!="") {
            // Verify link and sharing properties only. Never parse or copy pairing material.
            // A failed bridge renewal may already have removed the transient file.
            // Pinned.Open permits only ERROR_FILE_NOT_FOUND, never an unsafe path.
            files.Open(Path.Combine(pair,"pair.json"),optional:rollback);
            files.Open(Path.Combine(pair,"host.pem"));
        }
        string host=profile["hostPython"] as string;
        if (host!="") {
            Require(LocalPath(host) && new DriveInfo(Path.GetPathRoot(host)).DriveType==DriveType.Fixed &&
                    String.Equals(Path.GetFileName(host),"python.exe",Same),DockerError);
            files.Open(host);
        }
        ComposeIdentity(Json(compose),roles,version,port,pair);
    }

    static void ListMatches(Map entry,string key,params string[] expected) {
        var actual=entry[key] as object[];
        Require(actual!=null && actual.SequenceEqual(expected),DockerError);
    }

    // Bind the installer to the saved project shape. The running desktop additionally
    // compares the full generated template and inspects the active Docker resources.
    static void ComposeIdentity(Map compose,string[] roles,string version,int port,string pair) {
        var services=compose["services"] as Map;
        Require(compose.Count==3 && compose["networks"] is Map && compose["volumes"] is Map &&
            services!=null && services.Count==roles.Length+1,DockerError);
        foreach (string role in roles.Concat(new[]{"ipc-init"})) {
            string service=role=="workbench" ? "sciauto-web" : "sciauto-"+Suffix(role);
            var item=services[service] as Map;
            string image="local/sciauto-"+Suffix(role=="ipc-init" ? "workbench" : role)+":"+version;
            Require(item!=null && image.Equals(item["image"]) && !item.ContainsKey("privileged") &&
                !item.ContainsKey("network_mode") && (role=="workbench" || !item.ContainsKey("ports")),DockerError);
        }
        var web=(Map)services["sciauto-web"];
        string value="${SCIAUTO_WEB_PORT:-"+port+"}";
        ListMatches(web,"ports","127.0.0.1:"+value+":"+value);
        ListMatches(web,"command","sciauto-workbench","--no-browser","--port",value,"--library","/data/projects");
        var env=web["environment"] as Map;
        Require(env!=null && "1".Equals(env["SCIAUTO_CONTAINER_MODE"]) && !env.ContainsKey("SCIAUTO_DIST_DIR") &&
            (pair=="" ? !env.ContainsKey("SCIAUTO_HOST_PAIR") : "/run/sciauto-host-pair".Equals(env["SCIAUTO_HOST_PAIR"])),
            DockerError);
        var mounts=new List<string>{"sciauto_projects:/data/projects",
            "sciauto_vault:/home/sciauto/.sciauto_blind_vault",
            "sciauto_credentials:/home/sciauto/.config/sciauto/credentials","sciauto_ipc:/run/sciauto-ipc"};
        if (pair!="") mounts.Add(pair.Replace('\\','/')+":/run/sciauto-host-pair:ro");
        ListMatches(web,"volumes",mounts.ToArray());
    }

    static Dictionary<string,object> Json(FileStream file) {
        Require(file.Length>0 && file.Length<=1024*1024,ProfileError);
        file.Position=0;
        string text=new UTF8Encoding(false,true).GetString(new BinaryReader(file).ReadBytes((int)file.Length));
        var json=new JavaScriptSerializer { RecursionLimit=32 };
        // JavaScriptSerializer silently accepts duplicate keys. Include nested
        // roles, services and image maps, including escaped spellings of a key.
        var objects=new Stack<HashSet<string>>();
        int keyEnd=-1;
        foreach (Match token in Regex.Matches(text, @"""(?:[^""\\]|\\.)*""|[{}:]",
                                              RegexOptions.CultureInvariant,TimeSpan.FromSeconds(2))) {
            char c=token.Value[0];
            if (c=='{') {
                Require(objects.Count<32,ProfileError);
                objects.Push(new HashSet<string>(StringComparer.OrdinalIgnoreCase));
            }
            if (c=='}') {
                Require(objects.Count>0,ProfileError);
                objects.Pop();
            }
            if (c==':') Require(token.Index==keyEnd,ProfileError);
            if (c!='"') continue;
            int next=token.Index+token.Length;
            while (next<text.Length && Char.IsWhiteSpace(text[next])) ++next;
            if (next<text.Length && text[next]==':') {
                string key=json.Deserialize<string>(token.Value);
                Require(objects.Count>0 && key!="__type" && objects.Peek().Add(key),ProfileError);
                keyEnd=next;
            }
        }
        var data=json.DeserializeObject(text) as Map;
        Require(objects.Count==0 && data!=null,ProfileError);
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
