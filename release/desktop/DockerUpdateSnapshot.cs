using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;

// Hold immutable image references until the *running* release passes acceptance.
// Never copy project data, pairing secrets, or daemon PID files.
internal sealed class DockerUpdateSnapshot {
    readonly Func<string[],string> run;
    readonly DockerInventory inventory;
    readonly Dictionary<string,string> images;
    readonly Dictionary<string,string> originals=new Dictionary<string,string>();
    readonly Dictionary<string,string> pins=new Dictionary<string,string>();
    readonly Dictionary<string,byte[]> settings=new Dictionary<string,byte[]>();
    readonly string state, backup;
    string volumes;
    byte[] bindings;

    internal DockerUpdateSnapshot(Func<string[],string> run,Dictionary<string,string> images,
                                  DockerInventory inventory,string stateDir) {
        this.run=run;
        this.inventory=inventory;
        this.images=images;
        state=stateDir;
        backup=Path.Combine(state,"docker-update-"+Guid.NewGuid().ToString("N"));
    }

    static byte[] Read(string file) {
        using (var stream=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.Read)) {
            if ((File.GetAttributes(file)&FileAttributes.ReparsePoint)!=0 || stream.Length>1024*1024)
                throw new IOException("更新配置超出安全范围。");
            using (var reader=new BinaryReader(stream)) return reader.ReadBytes((int)stream.Length);
        }
    }

    byte[] Bindings() {
        try { return Read(Path.Combine(state,"restored.env")); }
        catch (FileNotFoundException) { return null; }
    }

    string Image(string tag) {
        string id=run(new[]{"image","inspect","--format","{{.Id}}",tag});
        if (!Regex.IsMatch(id,@"\Asha256:[0-9a-f]{64}\z")) throw new IOException("无法确认镜像身份。");
        return id;
    }

    internal void Pin() {
        volumes=inventory.VolumeIdentity();
        bindings=Bindings();
        foreach (var name in new[]{"setup-profile.json","compose.active.json"})
            settings.Add(name,Read(Path.Combine(state,name)));
        Directory.CreateDirectory(backup);
        try {
            foreach (var item in settings) File.WriteAllBytes(Path.Combine(backup,item.Key),item.Value);
            foreach (var item in images) {
                string tag=item.Value, id=Image(tag);
                string pin=tag.Substring(0,tag.LastIndexOf(':'))+":sciauto-update-"+Guid.NewGuid().ToString("N")+"-"+item.Key;
                originals.Add(tag,id);
                File.AppendAllText(Path.Combine(backup,"images.txt"),tag+" "+id+" "+pin+Environment.NewLine);
                run(new[]{"image","tag",id,pin});
                pins.Add(pin,id);
                if (Image(pin)!=id) throw new IOException("无法确认旧镜像已保留。");
            }
            CheckOriginal();
        } catch {
            Complete();
            throw;
        }
    }

    internal void CheckOriginal() {
        CheckVolumes();
        if (settings.Any(p=>!Read(Path.Combine(state,p.Key)).SequenceEqual(p.Value)) ||
            originals.Any(p=>Image(p.Key)!=p.Value))
            throw new IOException("工作台配置或镜像已变化。");
    }

    internal void CheckVolumes() {
        byte[] actual=Bindings();
        if ((bindings==null ? actual!=null : actual==null || !bindings.SequenceEqual(actual)) ||
            volumes!=inventory.VolumeIdentity())
            throw new IOException("数据卷或恢复记录已变化，已停止自动启动。");
    }

    void Replace(string name,byte[] bytes) {
        string target=Path.Combine(state,name);
        if (File.Exists(target) && Read(target).SequenceEqual(bytes)) return;
        string tmp=Path.Combine(state,Guid.NewGuid().ToString("N")+".tmp");
        using (var file=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write,FileShare.None)) {
            file.Write(bytes,0,bytes.Length);
            file.Flush(true);
        }
        try {
            if (File.Exists(target)) File.Replace(tmp,target,null);
            else File.Move(tmp,target);
        } finally { if (File.Exists(tmp)) File.Delete(tmp); }
    }

    internal void Restore() {
        CheckVolumes();
        foreach (var pin in pins)
            if (Image(pin.Key)!=pin.Value) throw new IOException("旧镜像引用已变化，保留恢复记录。");
        foreach (var item in settings) Replace(item.Key,item.Value);
        foreach (var item in originals) run(new[]{"image","tag",item.Value,item.Key});
        CheckOriginal();
    }

    // A failed cleanup must never trigger a rollback of an already accepted release.
    internal bool Retained { get; private set; }
    internal string Backup { get { return backup; } }
    internal void Complete() {
        foreach (var pin in pins) {
            try {
                if (Image(pin.Key)==pin.Value) run(new[]{"image","rm","--no-prune",pin.Key});
                else Retained=true;
            } catch (Exception) { Retained=true; }
        }
        if (Retained) return;
        try {
            if ((File.GetAttributes(backup)&FileAttributes.ReparsePoint)!=0) { Retained=true; return; }
            foreach (var name in settings.Keys.Concat(new[]{"images.txt"}))
                File.Delete(Path.Combine(backup,name));
            Directory.Delete(backup,false);
        } catch (Exception) { Retained=true; }
    }
}
