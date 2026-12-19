using System;
using System.Collections.Generic;

// Scanner results have no authority outside these two fixed roots. Protected
// inventory is display-only and is never converted into removal candidates.
internal sealed class MaintenanceGroup {
    internal string Id, Title, Description, Path, Unavailable;
    internal bool PackageRoot;
    internal long RetainedBytes;
    internal List<string> Directories = new List<string>();
    internal Dictionary<string,string> Digests = new Dictionary<string,string>(StringComparer.Ordinal);
}
