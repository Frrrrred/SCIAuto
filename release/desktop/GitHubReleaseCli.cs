using System;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Threading.Tasks;

// Called only from an explicit native release check. The host CLI owns authentication.
// No argument, working directory, auth material or destination comes from the web view.
internal static partial class GitHubReleaseCli {
    const int Limit=512*1024;

    static ProcessStartInfo Request(string exe) {
        var spec=new ProcessStartInfo(exe,"api --hostname github.com --method GET repos/Frrrrred/SCIAuto/releases/latest") {
            WorkingDirectory=Path.GetDirectoryName(exe), UseShellExecute=false, CreateNoWindow=true,
            RedirectStandardInput=true, RedirectStandardOutput=true, RedirectStandardError=true
        };
        var env=spec.EnvironmentVariables;
        env.Clear();
        foreach (var key in new[]{"SystemRoot","WINDIR","TEMP","TMP","USERPROFILE","APPDATA","LOCALAPPDATA",
                                  "HTTPS_PROXY","HTTP_PROXY","NO_PROXY"}) {
            string value=Environment.GetEnvironmentVariable(key);
            if (!String.IsNullOrEmpty(value)) env[key]=value;
        }
        env["GH_PROMPT_DISABLED"]="1";
        env["GH_NO_UPDATE_NOTIFIER"]="1";
        env["GH_NO_EXTENSION_UPDATE_NOTIFIER"]="1";
        env["GH_PAGER"]="";
        return spec;
    }

    static async Task<byte[]> Output(Stream source) {
        using (var bytes=new MemoryStream()) {
            var buffer=new byte[8192];
            int n;
            while ((n=await source.ReadAsync(buffer,0,buffer.Length).ConfigureAwait(false))>0) {
                if (bytes.Length+n>Limit) {
                    await source.CopyToAsync(Stream.Null).ConfigureAwait(false);
                    return new byte[0];
                }
                bytes.Write(buffer,0,n);
            }
            return bytes.ToArray();
        }
    }

    static byte[] Run(ProcessStartInfo spec,int milliseconds) {
        using (var child=Process.Start(spec)) {
            child.StandardInput.Close();
            var output=Output(child.StandardOutput.BaseStream);
            var errors=child.StandardError.BaseStream.CopyToAsync(Stream.Null);
            if (!child.WaitForExit(milliseconds)) {
                try { child.Kill(); } catch (InvalidOperationException) { }
                child.WaitForExit(1000);
                return null;
            }
            if (child.ExitCode!=0 || !Task.WaitAll(new Task[]{output,errors},1500)) return null;
            return output.Result;
        }
    }

    internal static byte[] ReadLatest() {
        try {
            var root=Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            if (String.IsNullOrEmpty(root) || !Path.IsPathRooted(root)) return null;
            string exe=Path.Combine(root,"GitHub CLI","gh.exe");
            if (!File.Exists(exe)) return null;
            using (File.OpenRead(exe)) {
                if (!SignedProgram.PublishedBy(exe,"GitHub, Inc")) return null;
                return Run(Request(exe),15000);
            }
        } catch (IOException) { return null; }
          catch (UnauthorizedAccessException) { return null; }
          catch (CryptographicException) { return null; }
          catch (System.ComponentModel.Win32Exception) { return null; }
          catch (AggregateException) { return null; }
    }
}
