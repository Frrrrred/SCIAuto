using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.IO;

// The installer and the read-only maintenance inventory must trust the same bytes.
internal sealed class Package {
    internal readonly string Title, Scope, Name, Digest;
    internal readonly Uri Source;
    internal readonly int Bytes;

    internal Package(string title, string scope, string url, int bytes, string digest) {
        Title = title;
        Scope = scope;
        Source = new Uri(url);
        Name = Uri.UnescapeDataString(Path.GetFileName(Source.AbsolutePath));
        Bytes = bytes;
        Digest = digest;
    }
}

internal static class ProvisionPins {
    internal static readonly ReadOnlyDictionary<string, Package> All = new ReadOnlyDictionary<string, Package>(
        new Dictionary<string, Package>(StringComparer.Ordinal) {
            { "r", new Package("R 4.6.2", "安装到 SCIAuto 工具目录，仅供当前用户使用。",
                "https://cran.r-project.org/bin/windows/base/old/4.6.2/R-4.6.2-win.exe",
                91363600, "b0b0053baa1963b6d8a28c9642d50107ef9ce2f41c8b9a90e952846c8918b38a") },
            { "docker", new Package("Docker Desktop 4.102.0", "按当前用户安装。首次启动需自行确认许可，运行还需 WSL 2。",
                "https://desktop.docker.com/win/main/amd64/247973/Docker%20Desktop%20Installer.exe",
                605010864, "2316010b90643b9b762b57bb3b1711994a1b508478513d24cb63d6b24a9e2862") },
            { "typst", new Package("Typst 0.15.2", "仅安装到 SCIAuto 管理的 Python 虚拟环境。",
                "https://files.pythonhosted.org/packages/58/69/c30e8d8fdad3532f730a71f6f251028050f4c09d042da2d52123b73e21f8/typst-0.15.2-cp39-abi3-win_amd64.whl",
                29629447, "98b69d80bf15ce36528b89e68a83a5af130071865f0bf96e24c118fa114592ec") },
            { "xelatex", new Package("TinyTeX · XeLaTeX", "解压到 SCIAuto 工具目录，保留已有 TeX 环境。",
                "https://github.com/rstudio/tinytex-releases/releases/download/v2026.12.04/TinyTeX-v2026.12.04.zip",
                247208730, "9f9bcabca00fa0a776cb709c090176baf8cf1e210ec4cd23d13ead35ba24cf97") }
        });
}
