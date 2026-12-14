using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

// Only an explicit wizard action can reach Prepare. Discovery never opens a network connection.
internal static class ManagedPython {
    static readonly Dictionary<string, object> Pin = ReadPin();
    internal static readonly string Version = (string)Pin["version"];
    internal static readonly string ArchiveName = "python-" + Version + "-amd64.zip";
    static readonly int Size = (int)Pin["bytes"];

    static Dictionary<string, object> ReadPin() {
        using (var input = typeof(ManagedPython).Assembly.GetManifestResourceStream("SCIAuto.Python"))
        using (var reader = new StreamReader(input))
            return new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(reader.ReadToEnd());
    }

    static string Location(string state, string suffix) {
        return Path.Combine(state, "runtimes", "python-" + Version + suffix, "python.exe");
    }

    internal static bool IsManaged(string state, string path) {
        return String.Equals(path, Location(state, ""), StringComparison.OrdinalIgnoreCase) ||
               String.Equals(path, Location(state, "-repair"), StringComparison.OrdinalIgnoreCase);
    }

    internal static string Executable(string state) {
        string primary = Location(state, "");
        if (Ready(primary)) return primary;
        string repair = Location(state, "-repair");
        return Ready(repair) || Directory.Exists(Path.GetDirectoryName(primary)) ? repair : primary;
    }

    internal static bool Bundled(string root) {
        return File.Exists(Path.Combine(root, ArchiveName));
    }

    internal static bool IsArchive(string path) {
        return path.Trim().EndsWith(".zip", StringComparison.OrdinalIgnoreCase);
    }

    internal sealed class DownloadFailure : IOException {
        internal DownloadFailure(Exception error) : base("未能从 python.org 完成下载。请重试，或浏览选择官方 " + ArchiveName + "。", error) {}
    }

    internal static HttpWebResponse Connect(HttpWebRequest request, CancellationToken cancel) {
        // A synchronous proxy CONNECT may keep waiting even after Abort. Bound the wait independently.
        var response = request.GetResponseAsync();
        if (Task.WhenAny(response, Task.Delay(request.Timeout, cancel)).GetAwaiter().GetResult() == response)
            return (HttpWebResponse)response.GetAwaiter().GetResult();
        request.Abort();
        response.ContinueWith(t => {
            if (t.Status == TaskStatus.RanToCompletion) t.Result.Dispose();
            else if (t.IsFaulted) t.Exception.Handle(e => true);
        }, TaskScheduler.Default);
        cancel.ThrowIfCancellationRequested();
        throw new WebException("Connection timed out", WebExceptionStatus.Timeout);
    }

    static void Download(Stream output, Action<string> progress, CancellationToken cancel, IProgress<int> transfer) {
        var url = "https://www.python.org/ftp/python/" + Version + "/" + ArchiveName;
        // Older .NET Framework targets may otherwise default to TLS 1.0.
        if ((int)ServicePointManager.SecurityProtocol != 0 &&
            (ServicePointManager.SecurityProtocol & SecurityProtocolType.Tls12) == 0)
            ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
        var request = (HttpWebRequest)WebRequest.Create(url);
        request.AllowAutoRedirect = false;
        request.Timeout = request.ReadWriteTimeout = 30000;
        progress("正在连接 python.org…");
        using (var response = Connect(request, cancel))
        using (cancel.Register(request.Abort)) {
            if (response.StatusCode != HttpStatusCode.OK ||
                (response.ContentLength >= 0 && response.ContentLength != Size))
                throw new InvalidDataException("Python 下载大小异常，请重试或使用离线安装包。");
            using (Stream source = response.GetResponseStream()) {
                progress("正在下载 Python " + Version + "…");
                byte[] buffer = new byte[65536];
                int count, percent = -1;
                while ((count = source.Read(buffer, 0, buffer.Length)) > 0) {
                    cancel.ThrowIfCancellationRequested();
                    if (output.Length + count > Size) throw new InvalidDataException("Python 下载内容过大。");
                    output.Write(buffer, 0, count);
                    int next = (int)(output.Length * 100 / Size);
                    if (next != percent) {
                        if (transfer != null) transfer.Report(next);
                        percent = next;
                    }
                }
                if (output.Length != Size) throw new EndOfStreamException();
            }
        }
    }

    static void ExtractVerified(Stream input, string stage, Action<string> progress) {
        progress("正在校验 Python 安装包…");
        input.Position = 0;
        using (var sha = new SHA256Cng()) {
            if (input.Length != Size || !String.Equals(BitConverter.ToString(sha.ComputeHash(input)).Replace("-", ""),
                    (string)Pin["sha256"], StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Python 安装包校验失败，未安装。请重新获取官方安装包。");
        }
        progress("正在解压 Python " + Version + "…");
        input.Position = 0;
        using (var archive = new ZipArchive(input, ZipArchiveMode.Read, true))
            archive.ExtractToDirectory(stage);
    }

    static void StageRuntime(string archive, string stage, Action<string> progress, CancellationToken cancel, IProgress<int> transfer) {
        if (archive != null) {
            using (var file = File.OpenRead(archive))
                ExtractVerified(file, stage, progress);
            return;
        }
        using (var file = new MemoryStream(Size)) {
            try { Download(file, progress, cancel, transfer); }
            catch (Exception error) {
                cancel.ThrowIfCancellationRequested();
                if (!(error is WebException || error is IOException)) throw;
                throw new DownloadFailure(error);
            }
            cancel.ThrowIfCancellationRequested();
            ExtractVerified(file, stage, progress);
        }
    }

    internal static bool Ready(string path) {
        return File.Exists(path) && File.Exists(Path.Combine(Path.GetDirectoryName(path), "Lib", "venv", "__init__.py"));
    }

    internal static string Prepare(string root, string state, Action<string> progress, bool offline = true,
                                   string archive = null, CancellationToken cancel = default(CancellationToken),
                                   IProgress<int> transfer = null) {
        string exe = Executable(state);
        if (Ready(exe)) return exe;
        string target = Path.GetDirectoryName(exe);
        if (Directory.Exists(target) && !Ready(exe))
            throw new IOException("专用 Python 目录不完整，已保留原文件。请浏览选择其他 Python 3.11+，或检查目录 " + target);
        Directory.CreateDirectory(Path.GetDirectoryName(target));
        string stage = Path.Combine(Path.GetDirectoryName(target), ".new-" + Guid.NewGuid().ToString("N").Substring(0, 12));
        try {
            StageRuntime(archive ?? (offline ? Path.Combine(root, ArchiveName) : null), stage, progress, cancel, transfer);
            cancel.ThrowIfCancellationRequested();
            if (!Ready(Path.Combine(stage, "python.exe"))) throw new InvalidDataException("Python 组件不完整。");
            try { Directory.Move(stage, target); }
            catch (IOException) {
                // An overlapping wizard may have published this exact version first.
                if (!Ready(exe)) throw;
            }
            return exe;
        } finally {
            if (Directory.Exists(stage)) Directory.Delete(stage, true);
        }
    }
}
