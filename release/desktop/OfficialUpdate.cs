using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Cache;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32.SafeHandles;
using Map = System.Collections.Generic.Dictionary<string,object>;

// Only explicit desktop actions check for or download an update. No browser identity.
internal static partial class OfficialUpdate {
    const string Api = "https://api.github.com/repos/Frrrrred/SCIAuto/releases";
    const string Web = "https://github.com/Frrrrred/SCIAuto/releases";
    const string Prefix = "SCIAuto-1.0.0-windows-x64";
    const string Installer = Prefix+"-offline.exe";
    const string Sums = "SHA256SUMS";
    const int JsonLimit = 512*1024;
    static readonly string[] Packages = {Installer,Prefix+".exe",Prefix+"-quick.zip",Prefix+"-offline-quick.zip"};

    sealed class Rejected : IOException {
        internal Rejected() : base("官方发布信息、来源或安装包校验未通过，已停止升级。") { }
    }

    static void Require(bool ok) {
        if (!ok) throw new Rejected();
    }

    sealed class Reply : IDisposable {
        internal int Status;
        internal Stream Body;
        internal long Length;
        internal string Type, Location, Encoding, Remaining, RetryAfter, Reset;
        internal IDisposable Owner, Abort;
        internal Reply(int status, Stream body, long length, string type, string location=null) {
            Status=status; Body=body; Length=length; Type=type; Location=location;
        }
        public void Dispose() {
            try { Body.Dispose(); }
            finally {
                if (Owner!=null) Owner.Dispose();
                if (Abort!=null) Abort.Dispose();
            }
        }
    }

    static Reply Get(string url, CancellationToken token) {
        token.ThrowIfCancellationRequested();
        // Match ManagedPython's legacy Framework fallback, leaving OS defaults intact.
        if ((int)ServicePointManager.SecurityProtocol!=0 &&
            (ServicePointManager.SecurityProtocol & SecurityProtocolType.Tls12)==0)
            ServicePointManager.SecurityProtocol=SecurityProtocolType.Tls12;
        var request=WebRequest.CreateHttp(url);
        request.AllowAutoRedirect=false;
        request.UseDefaultCredentials=false;
        request.Credentials=null;
        request.Proxy=WebRequest.GetSystemWebProxy();
        request.Proxy.Credentials=null;
        request.CookieContainer=null;
        request.CachePolicy=new RequestCachePolicy(RequestCacheLevel.NoCacheNoStore);
        request.UserAgent="SCIAuto-Desktop";
        request.Accept=url==Api+"/latest" ? "application/vnd.github+json" : "application/octet-stream";
        request.Headers["Accept-Encoding"]="identity";
        request.Timeout=20000;
        request.ReadWriteTimeout=30000;
        var abort=token.Register(request.Abort);
        HttpWebResponse response=null;
        try {
            try { response=(HttpWebResponse)request.GetResponse(); }
            catch (WebException e) {
                // Framework reports HTTP 403/429 as exceptions. Preserve the response headers.
                if (e.Status!=WebExceptionStatus.ProtocolError || !(e.Response is HttpWebResponse)) throw;
                response=(HttpWebResponse)e.Response;
            }
            return new Reply((int)response.StatusCode,response.GetResponseStream(),response.ContentLength,
                             response.ContentType,response.Headers["Location"]) {
                Remaining=response.Headers["X-RateLimit-Remaining"], Reset=response.Headers["X-RateLimit-Reset"],
                RetryAfter=response.Headers["Retry-After"],
                Encoding=response.ContentEncoding, Owner=response, Abort=abort
            };
        } catch (Exception e) {
            abort.Dispose();
            if (response!=null) response.Close();
            var web=e as WebException;
            if (web!=null && web.Response!=null) web.Response.Close();
            throw;
        }
    }

    static bool AllowedCdn(string url) {
        Uri address;
        return url!=null && url.Length<=8192 && !url.Any(c=>c<=' ' || c>=127 || c=='\\' || c=='#') &&
            (url.StartsWith("https://release-assets.githubusercontent.com/",StringComparison.Ordinal) ||
             url.StartsWith("https://objects.githubusercontent.com/",StringComparison.Ordinal)) &&
            Uri.TryCreate(url,UriKind.Absolute,out address) && address.UserInfo=="" && address.IsDefaultPort &&
            address.Scheme=="https" && (address.Host=="release-assets.githubusercontent.com" ||
                                       address.Host=="objects.githubusercontent.com");
    }

    static void Download(Func<string,Reply> send, string url, Stream target, long limit, bool metadata=false) {
        for (int hop=0; hop<2; hop++) {
            using (Reply r=send(url)) {
                if (metadata && Limited.Matches(r))
                    throw new Limited(r);
                if (metadata && (r.Status==403 || r.Status==401 || r.Status==408 || r.Status>=500))
                    throw new WebException();
                if (!metadata && hop==0 && (r.Status==301 || r.Status==302 || r.Status==303 ||
                                            r.Status==307 || r.Status==308)) {
                    Require(AllowedCdn(r.Location));
                    url=r.Location;
                    continue;
                }
                Require(r.Status==200 && (String.IsNullOrEmpty(r.Encoding) || r.Encoding=="identity"));
                Require(!metadata || (r.Type??"").Split(';')[0]=="application/json");
                Require(r.Length==-1 || (r.Length>0 && (metadata ? r.Length<=limit : r.Length==limit)));
                byte[] buf=new byte[65536];
                long total=0;
                int n;
                while ((n=r.Body.Read(buf,0,buf.Length))!=0) {
                    total+=n;
                    Require(total<=limit);
                    target.Write(buf,0,n);
                }
                Require(total>0 && (metadata || total==limit) && (r.Length==-1 || total==r.Length));
                return;
            }
        }
    }

    // JavaScriptSerializer accepts duplicate keys. Check the JSON token stream before deserialization.
    static readonly Regex Tokens=new Regex(
        @"\G(?:[ \t\r\n]+|""(?>[^""\\\x00-\x1f]|\\(?:[""\\/bfnrt]|u[0-9a-fA-F]{4}))*""|[{}\[\]:,]|true|false|null|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)",
        RegexOptions.CultureInvariant,TimeSpan.FromSeconds(2));

    static Map Metadata(byte[] json) {
        Require(json.Length>0 && json.Length<=JsonLimit);
        string text=new UTF8Encoding(false,true).GetString(json);
        var parser=new JavaScriptSerializer {MaxJsonLength=JsonLimit,RecursionLimit=32};
        var objects=new Stack<HashSet<string>>();
        string previous="";
        for (int i=0; i<text.Length;) {
            Match m=Tokens.Match(text,i);
            Require(m.Success && m.Index==i);
            i+=m.Length;
            if (Char.IsWhiteSpace(m.Value[0])) continue;
            if (m.Value=="{") {
                Require(objects.Count<32);
                objects.Push(new HashSet<string>(StringComparer.Ordinal));
            } else if (m.Value=="}") {
                Require(objects.Count>0);
                objects.Pop();
            } else if (m.Value==":") {
                Require(previous.StartsWith("\"",StringComparison.Ordinal) && objects.Count>0);
                string key=parser.Deserialize<string>(previous);
                Require(key!="__type" && objects.Peek().Add(key));
            }
            previous=m.Value;
        }
        var result=parser.DeserializeObject(text) as Map;
        Require(objects.Count==0 && result!=null);
        return result;
    }

    static int Revision(string tag) {
        var match=Regex.Match(tag??"",@"\Av1\.0\.0-r([1-9][0-9]{0,5})\z");
        Require(match.Success);
        return Int32.Parse(match.Groups[1].Value,CultureInfo.InvariantCulture);
    }

    static long Positive(object value) {
        Require(value is int || value is long);
        long n=Convert.ToInt64(value,CultureInfo.InvariantCulture);
        Require(n>0);
        return n;
    }

    sealed class Asset {
        internal string Hash, Url;
        internal long Size;
    }

    static Dictionary<string,Asset> Validate(Map meta,string tag) {
        long release=Positive(meta["id"]);
        Require(Object.Equals(meta["draft"],false) && Object.Equals(meta["prerelease"],false));
        Require((string)meta["url"]==Api+"/"+release && (string)meta["html_url"]==Web+"/tag/"+tag);
        DateTime date=DateTime.ParseExact((string)meta["published_at"],"yyyy-MM-dd'T'HH:mm:ss'Z'",
            CultureInfo.InvariantCulture,DateTimeStyles.AssumeUniversal|DateTimeStyles.AdjustToUniversal);
        Require(date<=DateTime.UtcNow.AddMinutes(5));
        var rows=meta["assets"] as object[];
        Require(rows!=null && rows.Length==Packages.Length+1);
        var result=new Dictionary<string,Asset>(StringComparer.Ordinal);
        var ids=new HashSet<long>();
        foreach (object item in rows) {
            var row=item as Map;
            Require(row!=null);
            long id=Positive(row["id"]), size=Positive(row["size"]);
            string name=(string)row["name"], digest=(string)row["digest"];
            string url=Web+"/download/"+tag+"/"+name;
            Require(ids.Add(id) && (name==Sums || Packages.Contains(name)) && !result.ContainsKey(name));
            Require((string)row["state"]=="uploaded" && (string)row["url"]==Api+"/assets/"+id);
            Require((string)row["browser_download_url"]==url && size<=(name==Sums?4096:1024*1024*1024));
            Require(Regex.IsMatch(digest??"",@"\Asha256:(?!0{64}\z)[a-f0-9]{64}\z"));
            result.Add(name,new Asset { Hash=digest.Substring(7), Url=url, Size=size });
        }
        return result;
    }

    static void Verify(Stream input, Asset asset) {
        input.Position=0;
        using (var sha=SHA256.Create()) {
            string hash=BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant();
            Require(input.Length==asset.Size && hash==asset.Hash);
        }
    }

    // Mirror windows_package.wrap and Bootstrap's section-end marker. Reject appended data.
    static void VerifyWrapper(Stream stream) {
        stream.Position=0;
        var reader=new BinaryReader(stream);
        Require(reader.ReadUInt16()==0x5a4d);
        stream.Position=60;
        long pe=reader.ReadUInt32();
        Require(pe>=64 && pe+24<stream.Length);
        stream.Position=pe;
        Require(reader.ReadUInt32()==0x4550 && reader.ReadUInt16()==0x8664);
        int count=reader.ReadUInt16();
        stream.Position=pe+20;
        int optional=reader.ReadUInt16();
        Require(count>=1 && count<=96 && optional>=112 && (reader.ReadUInt16()&0x2002)==2 && reader.ReadUInt16()==0x20b);
        long table=pe+24+optional, end=0;
        for (int i=0; i<count; i++) {
            stream.Position=table+i*40+16;
            long length=reader.ReadUInt32(), start=reader.ReadUInt32();
            Require(length==0 || start>=table+40*count);
            end=Math.Max(end,start+length);
        }
        Require(end>0 && end+48+8<=stream.Length);
        stream.Position=end;
        Require(Encoding.ASCII.GetString(reader.ReadBytes(8))=="SCIAUTO1" && reader.ReadInt64()==stream.Length-end-48);
        byte[] expected=reader.ReadBytes(32);
        Require(reader.ReadUInt64()==0xe11ab1a1e011cfd0UL);
        stream.Position=end+48;
        using (var sha=SHA256.Create()) Require(sha.ComputeHash(stream).SequenceEqual(expected));
    }

    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
    static extern SafeFileHandle CreateFile(string name,uint access,FileShare sharing,IntPtr security,
                                            int creation,int flags,IntPtr template);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
    static extern bool CreateDirectory(string path, IntPtr security);
    [DllImport("kernel32.dll",SetLastError=true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle handle,[Out] byte[] info);
    [DllImport("kernel32.dll",SetLastError=true)]
    static extern bool SetFileInformationByHandle(SafeFileHandle handle,int kind,byte[] info,int size);

    static byte[] Info(SafeFileHandle handle,bool directory) {
        var info=new byte[52]; // BY_HANDLE_FILE_INFORMATION
        Require(!handle.IsInvalid && GetFileInformationByHandle(handle,info));
        var attrs=(FileAttributes)BitConverter.ToUInt32(info,0);
        Require((attrs&(FileAttributes.ReparsePoint|FileAttributes.Offline))==0);
        Require(((attrs&FileAttributes.Directory)!=0)==directory);
        Require(directory || BitConverter.ToUInt32(info,40)==1);
        return info;
    }

    static bool SameFile(SafeFileHandle handle,byte[] original) {
        var info=Info(handle,false);
        return BitConverter.ToUInt32(info,28)==BitConverter.ToUInt32(original,28) &&
               BitConverter.ToUInt64(info,44)==BitConverter.ToUInt64(original,44);
    }

    internal sealed class Media : IDisposable {
        internal readonly string Tag, Path;
        readonly List<SafeFileHandle> pins=new List<SafeFileHandle>();
        FileStream reader;
        byte[] identity;
        bool launched, disposed, created;

        internal Media(string home,string tag) {
            Tag=tag;
            Require(!String.IsNullOrEmpty(home) && System.IO.Path.IsPathRooted(home));
            string dir=System.IO.Path.Combine(home,"SCIAuto","updates",Guid.NewGuid().ToString("N"));
            Path=System.IO.Path.Combine(dir,Installer);
            string root=System.IO.Path.GetPathRoot(dir);
            Require(root.Length==3 && new DriveInfo(root).DriveType==DriveType.Fixed);
            string current=root;
            try {
                // Pin all ancestors against rename/replacement, and never traverse a junction.
                foreach (string part in dir.Substring(root.Length).Split('\\')) {
                    Require(part.Length>0 && part!="." && part!="..");
                    current=System.IO.Path.Combine(current,part);
                    if (current==dir) {
                        Require(CreateDirectory(current,IntPtr.Zero));
                        created=true;
                    } else if (!Directory.Exists(current)) {
                        Directory.CreateDirectory(current);
                    }
                    var pin=CreateFile(current,0x80,FileShare.ReadWrite,IntPtr.Zero,3,0x02200000,IntPtr.Zero);
                    pins.Add(pin);
                    Info(pin,true);
                }
            } catch { Dispose(); throw; }
        }

        internal void Receive(Action<Stream> write,Action<Stream> check) {
            using (var file=new FileStream(Path,FileMode.CreateNew,FileAccess.ReadWrite,FileShare.Read)) {
                identity=Info(file.SafeFileHandle,false);
                write(file);
                file.Flush(true);
                // This reader bridges the change of sharing mode without allowing a rename.
                using (var anchor=File.Open(Path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite)) {
                    file.Close();
                    reader=File.OpenRead(Path);
                }
            }
            Require(SameFile(reader.SafeFileHandle,identity));
            check(reader);
        }

        internal void Launched() {
            Require(!disposed && reader!=null);
            launched=true;
        }

        public void Dispose() {
            if (disposed) return;
            disposed=true;
            try {
                if (reader!=null) reader.Dispose();
                if (!launched && identity!=null) {
                    // Disposition by handle, only if the path still identifies our single owned file.
                    using (var own=CreateFile(Path,0x10080,FileShare.Read,IntPtr.Zero,3,0x00200000,IntPtr.Zero)) {
                        Require(SameFile(own,identity) && SetFileInformationByHandle(own,4,new byte[]{1},1));
                    }
                }
            } finally {
                for (int i=pins.Count-1;i>=0;i--) pins[i].Dispose();
                if (!launched && created) {
                    try { Directory.Delete(System.IO.Path.GetDirectoryName(Path),false); }
                    catch (IOException) { }
                    catch (UnauthorizedAccessException) { }
                }
            }
        }
    }

    sealed class Limited : IOException {
        readonly string retry, reset;
        internal Limited(Reply response) {
            retry=response.RetryAfter;
            reset=response.Reset;
        }

        static double? RetryDelay(string value,DateTime now) {
            long seconds;
            DateTime date;
            if (Int64.TryParse(value,NumberStyles.None,CultureInfo.InvariantCulture,out seconds))
                return seconds;
            if (DateTime.TryParseExact(value,"r",CultureInfo.InvariantCulture,
                     DateTimeStyles.AssumeUniversal|DateTimeStyles.AdjustToUniversal,out date))
                return (date-now).TotalSeconds;
            return null;
        }

        internal static bool Matches(Reply reply) {
            return reply.Status==429 || (reply.Status==403 && ((reply.Remaining??"").Trim()=="0" ||
                RetryDelay(reply.RetryAfter,DateTime.UtcNow).HasValue));
        }

        internal int Seconds(DateTime now) {
            long epoch;
            double delay=RetryDelay(retry,now)??-1;
            if (Int64.TryParse(reset,NumberStyles.None,CultureInfo.InvariantCulture,out epoch)) {
                var origin=new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc);
                delay=Math.Max(delay,epoch-(now-origin).TotalSeconds);
            }
            return delay<0 ? 60 : (int)Math.Min(3600,Math.Max(15,Math.Ceiling(delay)));
        }
    }

    sealed class Release {
        internal readonly string Tag;
        internal readonly int Number;
        internal readonly Dictionary<string,Asset> Assets;

        internal Release(Func<string,Reply> send) {
            // An unavailable CLI permits the fixed public endpoint. Never retry invalid data elsewhere.
            byte[] data=GitHubReleaseCli.ReadLatest();
            if (data==null) {
                using (var json=new MemoryStream()) {
                    Download(send,Api+"/latest",json,JsonLimit,true);
                    data=json.ToArray();
                }
            }
            var meta=Metadata(data);
            Tag=(string)meta["tag_name"];
            Number=Revision(Tag);
            Assets=Validate(meta,Tag);
        }
    }

    // Coalesce simultaneous checks. Cache only the validated tag or a fixed status, never a URL or asset.
    sealed class ReleaseChecks {
        readonly Func<DateTime> clock;
        readonly object gate=new object();
        string result;
        DateTime expires;

        internal ReleaseChecks(Func<DateTime> utcNow) { clock=utcNow; }

        Release Refresh(Func<string,Reply> send) {
            try {
                var release=new Release(send);
                result=release.Tag;
                expires=clock().AddSeconds(60);
                return release;
            } catch (Limited e) {
                var now=clock();
                result="limited";
                expires=now.AddSeconds(e.Seconds(now));
            } catch (Exception e) {
                bool offline=e is WebException || e is OperationCanceledException || e is TimeoutException ||
                             (e is IOException && !(e is Rejected));
                result=offline ? "offline" : "invalid";
                expires=clock().AddSeconds(15);
            }
            return null;
        }

        internal string Check(Func<string,Reply> send) {
            lock (gate) {
                if (clock()>=expires) Refresh(send);
                return result;
            }
        }

        internal Release Fresh(Func<string,Reply> send) {
            lock (gate) {
                if (result=="limited" && clock()<expires) throw new WebException();
                var release=Refresh(send);
                if (release==null && result!="invalid") throw new WebException();
                Require(release!=null);
                return release;
            }
        }
    }

    static readonly ReleaseChecks Checks=new ReleaseChecks(()=>DateTime.UtcNow);

    internal static string CheckLatest() {
        using (var timeout=new CancellationTokenSource(TimeSpan.FromSeconds(45))) {
            return Checks.Check(url=>Get(url,timeout.Token));
        }
    }

    // Tests add a partial class only in their own assembly. Production always supplies Get.
    static Media FetchFrom(Func<string,Reply> send,string home,ReleaseChecks checks=null) {
        try {
            var release=(checks??Checks).Fresh(send);
            if (release.Number<=Revision(DesktopRevision.Tag)) return null;
            string tag=release.Tag;
            var assets=release.Assets;

            var manifest=assets[Sums];
            using (var sums=new MemoryStream()) {
                Download(send,manifest.Url,sums,manifest.Size);
                Verify(sums,manifest);
                string canonical=String.Concat(Packages.OrderBy(n=>n,StringComparer.Ordinal)
                    .Select(n=>assets[n].Hash+"  "+n+"\n"));
                Require(sums.ToArray().SequenceEqual(Encoding.ASCII.GetBytes(canonical)));
            }
            var asset=assets[Installer];
            var media=new Media(home,tag);
            try {
                media.Receive(s=>Download(send,asset.Url,s,asset.Size),s=>{ Verify(s,asset); VerifyWrapper(s); });
                return media;
            } catch { media.Dispose(); throw; }
        } catch (Exception e) {
            // A CDN redirect may include a short-lived query. Never expose the response or URL.
            if (e is WebException || e is OperationCanceledException || e is TimeoutException)
                throw new IOException("暂时无法连接 GitHub 或下载超时，请检查网络后重试。");
            if (e is IOException || e is UnauthorizedAccessException || e is CryptographicException ||
                e is ArgumentException || e is InvalidOperationException || e is FormatException ||
                e is OverflowException || e is InvalidCastException || e is KeyNotFoundException)
                throw new IOException("官方发布校验或本地安装包写入失败，已停止升级。");
            throw;
        }
    }

    internal static Media Fetch() {
        using (var timeout=new CancellationTokenSource(TimeSpan.FromMinutes(10))) {
            return FetchFrom(url=>Get(url,timeout.Token),Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData));
        }
    }
}
