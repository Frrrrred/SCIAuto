using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

// The preview and the commit use the same scanners. Never accept paths from
// a saved report or UI. Only selected, unchanged groups become removal files.
internal static class MaintenanceScan {
    static IEnumerable<MaintenanceGroup> Groups(string state) {
        return RetiredEnvironment.Scan(state).Concat(RetiredPackages.Scan(state));
    }

    static string Root(UninstallPlan plan,MaintenanceGroup group) {
        string root = group.PackageRoot ? Path.Combine(Path.GetDirectoryName(plan.State),"packages") : plan.State;
        UninstallPlan.CheckDirectory(root);
        return root;
    }

    internal static void Append(UninstallPlan plan) {
        if (!Directory.Exists(plan.State)) return;
        var items=plan.Options.ToList();
        foreach (var group in Groups(plan.State)) {
            var item=new UninstallOption { Id=group.Id, Title=group.Title, Path=group.Path, Deep=true,
                Description=group.Description, Unavailable=group.Unavailable, RetainedBytes=group.RetainedBytes };
            if (items.Any(o=>o.Id==item.Id)) throw new IOException("清理项重复，请重新检查。");
            items.Add(item);
            if (!String.IsNullOrEmpty(item.Unavailable)) continue;
            try {
                if (group.Digests.Count==0 || plan.Profile==null) throw new IOException();
                string root=Root(plan,group);
                var files=group.Digests.Select(entry=>RemovalFile.Read(root,entry.Key,item.Id)).ToArray();
                if (files.Any(file=>!file.Matches(group.Digests[file.Name]))) throw new IOException();
                item.Bytes=files.Sum(file=>file.Bytes);
                item.Count=files.Length;
                plan.Files.AddRange(files);
            } catch (Exception ex) {
                if (!(ex is IOException || ex is UnauthorizedAccessException)) throw;
                item.Unavailable="文件已变化或被占用，保留整组。";
                item.RetainedBytes=-1;
            }
        }
        plan.Options=items.ToArray();
    }

    internal static void Verify(UninstallPlan plan,string[] selected) {
        plan.RetiredFolders.Clear();
        var deep=plan.Options.Where(o=>o.Deep && selected.Contains(o.Id)).ToArray();
        if (deep.Length==0) return;
        var inventory=Groups(plan.State).ToDictionary(group=>group.Id);
        foreach (var item in deep) {
            MaintenanceGroup group;
            if (inventory.TryGetValue(item.Id,out group) && String.IsNullOrEmpty(group.Unavailable)
                && group.Digests.Count==item.Count && group.Path==item.Path) {
                string root=Root(plan,group);
                var files=plan.Files.Where(f=>f.Group==item.Id).ToArray();
                if (files.Length==item.Count && files.All(f=>f.Root==root &&
                        group.Digests.ContainsKey(f.Name) && f.Matches(group.Digests[f.Name]))) {
                    plan.RetiredFolders.AddRange(group.Directories.Select(folder=>UserInstall.SafePath(root,folder)));
                    continue;
                }
            }
            throw new IOException("历史文件、使用状态或归属记录已变化。请重新预览，原文件已保留。");
        }
    }
}
