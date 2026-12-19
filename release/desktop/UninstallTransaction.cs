using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;

// Registration is the commit point. Never run a recursive removal over the
// installation or state directory, including during rollback or final cleanup.
internal sealed class UninstallTransaction {
    readonly UninstallPlan plan;
    readonly RemovalFile[] candidates;
    readonly bool rebuild;
    readonly string stage;
    readonly Dictionary<string,RemovalFile> pending = new Dictionary<string,RemovalFile>();
    readonly Stack<Action> undo = new Stack<Action>();

    internal UninstallTransaction(UninstallPlan plan,string[] selected) {
        this.plan=plan;
        candidates=plan.Files.Where(f=>f.Group=="app" || selected.Contains(f.Group)).ToArray();
        rebuild=selected.Contains("rebuild");
        stage=Path.Combine(Path.GetDirectoryName(plan.Root),"SCIAuto-"+Guid.NewGuid().ToString("N"));
    }

    internal void Run(Action commit) {
        plan.Maintenance.Check();
        foreach (var file in candidates) file.Check();
        Directory.CreateDirectory(stage);
        try {
            foreach (var item in candidates) Stage(item);
            RetireMaintenance();
            if (plan.Profile!=null) plan.Profile.Check();
            if (rebuild) WriteRequest();
            commit();
        } catch (Exception failure) {
            UserInstall.Rollback(undo,failure,stage);
            RemoveEmpty(stage);
            throw;
        }
        FinalizeRemoval();
    }

    void Stage(RemovalFile file) {
        var saved = UserInstall.SafePath(stage,Guid.NewGuid().ToString("N"));
        File.Move(file.FullName,saved);
        undo.Push(()=>File.Move(saved,file.FullName));
        file.CheckAt(saved);
        pending.Add(saved,file);
    }

    void RetireMaintenance() {
        // The OS keeps the executing image mapped. Rename it on the same
        // volume and leave it for the user's normal temporary-file cleanup.
        string temp = Path.GetTempPath();
        bool same = String.Equals(Path.GetPathRoot(temp),Path.GetPathRoot(stage),StringComparison.OrdinalIgnoreCase);
        if (!same) temp=Path.GetDirectoryName(stage);
        UninstallPlan.CheckDirectory(temp);
        string retired=UserInstall.SafePath(temp,"SCIAuto-"+Guid.NewGuid().ToString("N")+".tmp");
        File.Move(plan.Maintenance.FullName,retired);
        undo.Push(()=>File.Move(retired,plan.Maintenance.FullName));
        plan.Maintenance.CheckAt(retired);
        if (!same) plan.Leftovers.Add(retired);
    }

    void WriteRequest() {
        var path=plan.Marker;
        var data=Encoding.UTF8.GetBytes("{\"schemaVersion\":1,\"profileSHA256\":\""+plan.Profile.Digest+"\"}\n");
        var request=UserInstall.SafePath(stage,"request.json");
        using (var file=new FileStream(request,FileMode.CreateNew,FileAccess.Write,FileShare.None)) {
            file.Write(data,0,data.Length);
            file.Flush(true);
        }
        var record=RemovalFile.Read(stage,"request.json","request");
        undo.Push(()=>{record.Check(); File.Delete(request);});
        File.Move(request,path);
        undo.Push(()=>{record.CheckAt(plan.Marker); File.Move(plan.Marker,request);});
        record.CheckAt(path);
    }

    void FinalizeRemoval() {
        foreach (var entry in pending) {
            try {
                UninstallPlan.CheckDirectory(stage);
                entry.Value.CheckAt(entry.Key);
                File.Delete(entry.Key);
                plan.RemovedCount++;
                plan.RemovedBytes+=entry.Value.Bytes;
            } catch (IOException) { plan.Leftovers.Add(entry.Key); }
              catch (UnauthorizedAccessException) { plan.Leftovers.Add(entry.Key); }
        }
        if (!RemoveEmpty(stage)) plan.Leftovers.Add(stage);
        var parents=candidates.Where(f=>f.Group=="app")
            .Select(f=>Path.GetDirectoryName(Path.Combine(plan.Root,f.Name))).Distinct();
        foreach (var folder in parents.OrderByDescending(p=>p.Length))
            for (string p=folder;p.Length>plan.Root.Length;p=Path.GetDirectoryName(p)) RemoveEmpty(p);
        RemoveEmpty(plan.Root);
        foreach (var file in candidates) {
            try {
                if (File.Exists(file.FullName) || Directory.Exists(file.FullName)) plan.Leftovers.Add(file.FullName);
            } catch (IOException) { plan.Leftovers.Add(file.Root); }
              catch (UnauthorizedAccessException) { plan.Leftovers.Add(file.Root); }
        }
        // Only empty parents of selected, verified historical files qualify.
        // Never walk over the contents of a user folder to delete a directory.
        var temporary=candidates.Where(f=>f.Group=="pkg-temporary")
            .Select(f=>Path.GetDirectoryName(Path.Combine(f.Root,f.Name)));
        foreach (string folder in plan.RetiredFolders.Concat(temporary).Distinct().OrderByDescending(p=>p.Length))
            if (!RemoveEmpty(folder)) plan.Leftovers.Add(folder);
    }

    static bool RemoveEmpty(string path) {
        try {
            UninstallPlan.CheckDirectory(path);
            if (Directory.Exists(path)) {
                RetiredEnvironment.CheckDirectoryStreams(path);
                Directory.Delete(path,false);
            }
            return true;
        } catch (IOException) { return false; }
          catch (UnauthorizedAccessException) { return false; }
    }
}
