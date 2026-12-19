using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;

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

    static int Main(string[] args) {
        int index=0;
        try {
            var cases=new JavaScriptSerializer().Deserialize<Dictionary<string,object>[]>(File.ReadAllText(args[0]));
            foreach (var test in cases) {
                Run(test,Path.Combine(Path.GetDirectoryName(args[0]),"合成 测试 "+index));
                index++;
            }
            Console.WriteLine("validated "+index);
            return 0;
        } catch (Exception e) {
            Console.Error.WriteLine("case "+index+" "+e.GetType().Name+" "+e.Message);
            return 1;
        }
    }
}
