param([Parameter(Mandatory)][string]$SourceDirectory, [Parameter(Mandatory)][string]$OutputIso)
$ErrorActionPreference = 'Stop'
$sourceRoot = (Get-Item -LiteralPath $SourceDirectory).FullName
$target = [IO.Path]::GetFullPath($OutputIso)
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
public static class SciautoOpticalStream {
    public static long Save(object source, string path) {
        IStream stream = (IStream)source;
        byte[] buffer = new byte[65536];
        IntPtr read = Marshal.AllocCoTaskMem(sizeof(int));
        try {
            using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None)) {
                while (true) {
                    stream.Read(buffer, buffer.Length, read);
                    int count = Marshal.ReadInt32(read);
                    if (count == 0) return output.Length;
                    if (count < 0 || count > buffer.Length || output.Length + count > 8388608)
                        throw new InvalidDataException("unexpected optical stream length");
                    output.Write(buffer, 0, count);
                }
            }
        } finally { Marshal.FreeCoTaskMem(read); }
    }
}
'@
$image = New-Object -ComObject IMAPI2FS.MsftFileSystemImage
$image.FileSystemsToCreate = 4
$image.VolumeName = 'SCIAUTO'
$image.Root.AddTree($sourceRoot, $false)
$result = $image.CreateResultImage()
[SciautoOpticalStream]::Save($result.ImageStream, $target)
