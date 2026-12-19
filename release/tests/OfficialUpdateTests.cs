using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

// No real gh executable, account or network in the test assembly.
internal static class GitHubReleaseCli {
    internal static byte[] Data;
    internal static int Calls;
    internal static byte[] ReadLatest() { Interlocked.Increment(ref Calls); return Data; }
}

// Only this offline test assembly has a fake transport. Never invoke Fetch().
internal static partial class OfficialUpdate {
    const string TestPrefix = "SCIAuto-1.0.0-windows-x64-offline.exe";
    const string CDN = "https://release-assets.githubusercontent.com/github-production-release-asset/10/test?sig=fixture";
    static void Assert(bool ok,string note) { if (!ok) throw new Exception(note); }

    sealed class MustNotRead : MemoryStream {
        public override int Read(byte[] buffer,int offset,int count) {
            throw new Exception("inconsistent length accepted before reading");
        }
    }

    static Reply Fixture(int code, byte[] bytes, string type, string location=null, long? length=null) {
        return new Reply(code,new MemoryStream(bytes), length ?? bytes.Length,type,location);
    }

    static void Run(Dictionary<string,object> sample, string home) {
        string mode=(string)sample["mode"], result=(string)sample["outcome"], tag=(string)sample["tag"];
        string json=new JavaScriptSerializer().Serialize(sample["meta"]);
        if (mode=="duplicate-json") json="{\"\\u0069d\":100,"+json.Substring(1);
        if (mode=="nested-duplicate") json=json.Replace("\"name\":", "\"\\u006eame\":\"x\",\"name\":");
        if (mode=="bad-json") json="{";
        if (mode=="too-large") json+=new string(' ',524288);
        var exe=Convert.FromBase64String((string)sample["installer"]);
        var sums=Convert.FromBase64String((string)sample["sums"]);
        string download="https://github.com/Frrrrred/SCIAuto/releases/download/"+tag+"/";
        int calls=0;
        Func<string,Reply> send=url=>{
            calls++;
            Assert(calls<=5,"request budget");
            if (calls==1) {
                Assert(url=="https://api.github.com/repos/Frrrrred/SCIAuto/releases/latest","wrong origin");
                return Fixture(mode=="api-error"?503:mode=="api-redirect"?302:200,Encoding.UTF8.GetBytes(json),
                    mode=="api-content"?"text/html":"application/json; charset=utf-8",mode=="api-redirect"?CDN:null);
            }
            bool list=calls==2;
            if (url!=CDN) Assert(url==download+(list?"SHA256SUMS":TestPrefix),"wrong asset");
            else Assert(mode=="redirect" || mode=="nested","unexpected redirect");
            if (list) {
                if (mode=="sum-digest") sums[0]^=1;
                if (mode=="sum-truncated") sums=sums.Take(sums.Length-1).ToArray();
                return Fixture(200,sums,"application/octet-stream");
            }
            var redirects=new Dictionary<string,string>{
                {"credentials",CDN.Replace("https://","https://user@")},{"external","https://other.invalid/path"},
                {"http",CDN.Replace("https:","http:")},{"lookalike",CDN.Replace(".com/",".com.test/")},
                {"port",CDN.Replace(".com/",".com:8443/")},{"fragment",CDN+"#fragment"}
            };
            if (redirects.ContainsKey(mode)) return Fixture(302,new byte[0],"",redirects[mode]);
            if (mode=="nested" || mode=="redirect" && url!=CDN) return Fixture(302,new byte[0],"",CDN);
            if (mode=="asset-timeout") throw new TimeoutException("fixture-private");
            if (mode=="junction") throw new Exception("traversed a directory junction");
            if (mode=="size-before-read")
                return new Reply(200,new MustNotRead(),exe.Length+1,"application/octet-stream");
            if (mode=="exe-digest") exe[0]^=1;
            long size=exe.Length;
            if (mode=="exe-truncated") exe=exe.Take(exe.Length-1).ToArray();
            var reply=Fixture(mode=="partial"?206:200,exe,"application/octet-stream",null,
                              mode=="chunked"?-1:mode=="exe-wrong-size"?size+1:size);
            if (mode=="encoded") reply.Encoding="gzip";
            return reply;
        };
        string path=null;
        try {
            using (Media m=FetchFrom(send,home)) {
                Assert(result!="blocked","accepted malformed response "+mode);
                if (result=="current") { Assert(m==null && calls==1,"downloaded downgrade"); return; }
                Assert(m!=null && m.Tag==tag,"missing media");
                path=m.Path;
                Assert(Path.GetFileName(path)==TestPrefix && File.ReadAllBytes(path).SequenceEqual(exe),"wrong file");
                Assert(path.StartsWith(Path.Combine(home,"SCIAuto","updates")+@"\"),"uncontrolled media path");
                try {
                    using (File.Open(path,FileMode.Open,FileAccess.Write,FileShare.ReadWrite))
                        throw new Exception("installer not locked");
                } catch (IOException) { }
                if (mode=="keep") m.Launched();
            }
            Assert(File.Exists(path)==(mode=="keep"),"launch retention failed");
        } catch (IOException error) {
            Assert(result=="blocked" && !error.Message.Contains("fixture-private") && !error.Message.Contains("?sig="),
                   "unexpected failure "+error.Message);
        }
        if (mode!="keep" && mode!="junction" && Directory.Exists(home))
            Assert(!Directory.EnumerateFiles(home,"*",SearchOption.AllDirectories).Any(),"partial package left");
    }

    static byte[] Json(Dictionary<string,object> sample) {
        return Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(sample["meta"]));
    }

    static void Quota(byte[] valid,string tag,int code,string remaining,string retry,string reset,
                      string result,int seconds) {
        var now=new DateTime(2026,1,1,0,0,0,DateTimeKind.Utc);
        var checks=new ReleaseChecks(()=>now);
        int calls=0;
        Func<string,Reply> send=url=>{
            if (++calls>1) return Fixture(200,valid,"application/json");
            return new Reply(code,new MustNotRead(),0,"") {Remaining=remaining,RetryAfter=retry,Reset=reset};
        };
        GitHubReleaseCli.Data=null;
        GitHubReleaseCli.Calls=0;
        Assert(checks.Check(send)==result && calls==1,"wrong quota status "+code);
        if (result=="limited") {
            try { FetchFrom(send,"",checks); throw new Exception("rate limit ignored"); }
            catch (IOException) { }
        }
        now=now.AddSeconds(seconds-1);
        Assert(checks.Check(send)==result && calls==1 && GitHubReleaseCli.Calls==1,"early retry "+code);
        now=now.AddSeconds(1);
        Assert(checks.Check(send)==tag && calls==2,"did not retry "+code);
    }

    static void CheckProtocol(Dictionary<string,object>[] cases,string home) {
        Func<string> entry=CheckLatest;
        Assert(entry!=null,"missing entry");
        var first=cases.Single(row=>Object.Equals(row["mode"],"direct"));
        var current=Json(cases.Single(row=>Object.Equals(row["tag"],DesktopRevision.Tag) &&
                                          Object.Equals(row["outcome"],"current")));
        var valid=Json(first);
        string tag=(string)first["tag"];
        var now=DateTime.UtcNow;
        int http=0;
        Func<string,Reply> send=url=>{
            Assert(url==Api+"/latest","unexpected endpoint");
            Interlocked.Increment(ref http);
            Thread.Sleep(20);
            return Fixture(200,valid,"application/json");
        };
        GitHubReleaseCli.Data=null;
        GitHubReleaseCli.Calls=0;
        var checks=new ReleaseChecks(()=>now);
        Parallel.For(0,12,i=>Assert(checks.Check(send)==tag,"concurrent status"));
        now=now.AddSeconds(59);
        Assert(checks.Check(send)==tag && http==1 && GitHubReleaseCli.Calls==1,"not coalesced");
        now=now.AddSeconds(1);
        GitHubReleaseCli.Data=current;
        Assert(checks.Check(send)==DesktopRevision.Tag && http==1 && GitHubReleaseCli.Calls==2,"CLI priority");

        GitHubReleaseCli.Data=valid;
        Func<string,Reply> assets=url=>{
            string prefix=Web+"/download/"+tag+"/";
            Assert(url==prefix+Sums || url==prefix+Installer,"unexpected API fallback");
            return Fixture(200,Convert.FromBase64String((string)first[url==prefix+Sums?"sums":"installer"]),
                           "application/octet-stream");
        };
        using (var media=FetchFrom(assets,home,checks)) {
            Assert(media!=null && media.Tag==tag && GitHubReleaseCli.Calls==3,"used stale current version");
        }
        GitHubReleaseCli.Data=current;
        Assert(FetchFrom(assets,home,checks)==null && GitHubReleaseCli.Calls==4,"used stale upgrade");
        var oversized=valid.Concat(Enumerable.Repeat((byte)' ',524289-valid.Length)).ToArray();
        var draft=Json(cases.Single(row=>Object.Equals(((Dictionary<string,object>)row["meta"])["draft"],true)));
        foreach (var bad in new[]{new byte[0],new byte[]{255},oversized,draft,
                                 Encoding.UTF8.GetBytes("{\"id\":200,"+Encoding.UTF8.GetString(valid).Substring(1))}) {
            GitHubReleaseCli.Data=bad;
            now=now.AddMinutes(2);
            int count=GitHubReleaseCli.Calls;
            Assert(checks.Check(send)=="invalid" && checks.Check(send)=="invalid","untrusted CLI metadata");
            Assert(GitHubReleaseCli.Calls==count+1 && http==1,"invalid CLI fallback/retry");
            try { FetchFrom(send,home,checks); throw new Exception("installed invalid CLI metadata"); }
            catch (IOException) { }
            Assert(http==1 && GitHubReleaseCli.Calls==count+2,"fetch did not revalidate");
        }
        GitHubReleaseCli.Data=null;
        Quota(valid,tag,429,null,"90","1767225710","limited",110);
        Quota(valid,tag,403,"0",null,"1767225680","limited",80);
        Quota(valid,tag,403,"1","120",null,"limited",120);
        Quota(valid,tag,403,null,"Thu, 01 Jan 2026 00:02:00 GMT",null,"limited",120);
        Quota(valid,tag,403,"1","invalid",null,"offline",15);
        Quota(valid,tag,403,null,null,null,"offline",15);
        Quota(valid,tag,503,null,null,null,"offline",15);
        Quota(valid,tag,302,null,null,null,"invalid",15);
        Quota(valid,tag,429,null,"garbage",null,"limited",60);
        Quota(valid,tag,429,null,"888888",null,"limited",3600);
        Quota(valid,tag,429,null,"0","1767225601","limited",15);
        Quota(valid,tag,429,null,"Thu, 01 Jan 2026 00:02:00 GMT",null,"limited",120);
        var failure=new ReleaseChecks(()=>now);
        Assert(failure.Check(u=>{throw new TimeoutException("fixture-private");})=="offline","timeout status");
        Assert(failure.Check(send)=="offline" && http==1,"failure not cached");
        now=now.AddSeconds(15);
        Assert(failure.Check(send)==tag && http==2,"offline status stuck");
        Console.WriteLine("quota protocol validated");
    }

    static int Main(string[] args) {
        int index=0;
        try {
            var cases=new JavaScriptSerializer().Deserialize<Dictionary<string,object>[]>(File.ReadAllText(args[0]));
            foreach (var test in cases) {
                Run(test,Path.Combine(Path.GetDirectoryName(args[0]),"合成 测试 "+index));
                index++;
            }
            CheckProtocol(cases,Path.Combine(Path.GetDirectoryName(args[0]),"metadata"));
            Console.WriteLine("validated "+index);
            return 0;
        } catch (Exception e) {
            Console.Error.WriteLine("case "+index+" "+e.GetType().Name+" "+e.Message);
            return 1;
        }
    }
}
