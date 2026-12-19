using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

internal sealed class DockerInventory {
    internal string identity = "volume A";
    internal string VolumeIdentity() { return identity; }
}

internal static class DockerSnapshotTest {
    static string Id(char c) { return "sha256:"+new string(c,64); }
    static void Assert(bool ok) { if (!ok) throw new Exception("unexpected transaction state"); }
    static void Reject(Action op) {
        try { op(); } catch (IOException) { return; }
        throw new Exception("unexpected success");
    }

    public static void Main() {
        var profile="setup-profile.json";
        var compose="compose.active.json";
        var images=new Dictionary<string,string>{{"workbench","local/test-web:1"},{"paper","local/test-paper:1"}};
        string web=images["workbench"], paper=images["paper"];
        foreach (string scenario in new[]{"restored","committed","changed","partial","offline"}) {
            File.WriteAllText(profile,"old profile");
            File.WriteAllText(compose,"old compose");
            File.WriteAllText("restored.env","bindings");
            var imagesByTag=new Dictionary<string,string>{{web,Id('a')},{paper,Id('b')}};
            var inventory=new DockerInventory();
            bool offline=false;
            Func<string[],string> docker=args=>{
                if (offline) throw new IOException("offline");
                string target=args.Last();
                Assert(args[0]=="image");
                if (args[1]=="inspect") return imagesByTag[target];
                if (args[1]=="tag") {
                    if (scenario=="partial" && args[2]==Id('b')) throw new IOException("tag failed");
                    imagesByTag[target]=args[2];
                } else {
                    Assert(args[1]=="rm" && target!=web && target!=paper);
                    imagesByTag.Remove(target);
                }
                return "";
            };
            var snapshot=new DockerUpdateSnapshot(docker,images,inventory,Directory.GetCurrentDirectory());
            if (scenario=="partial") {
                Reject(snapshot.Pin);
                Assert(imagesByTag.Count==2);
            } else {
                snapshot.Pin();
                Assert(imagesByTag.Count==4);
                snapshot.CheckVolumes();
                imagesByTag[web]=Id('c');
                File.WriteAllText(profile,"new profile");
                File.WriteAllText(compose,"new compose");
                if (scenario=="changed") {
                    inventory.identity="volume B";
                    Reject(snapshot.CheckVolumes);
                    inventory.identity="volume A";
                    File.WriteAllText("restored.env","changed");
                    Reject(snapshot.CheckVolumes);
                    Reject(snapshot.Restore);
                    Assert(imagesByTag[web]==Id('c') && File.ReadAllText(profile)=="new profile");
                    File.WriteAllText("restored.env","bindings");
                }
                if (scenario!="committed") {
                    if (scenario=="offline") {
                        offline=true;
                        Reject(snapshot.Restore);
                        Assert(imagesByTag.Count==4 && File.ReadAllText(profile)=="new profile");
                        offline=false;
                    }
                    snapshot.Restore();
                    Assert(imagesByTag[web]==Id('a') && File.ReadAllText(profile)=="old profile" &&
                           File.ReadAllText(compose)=="old compose");
                }
                snapshot.Complete();
                Assert(imagesByTag.Count==2 && imagesByTag[paper]==Id('b'));
                if (scenario=="committed") Assert(imagesByTag[web]==Id('c') && File.ReadAllText(profile)=="new profile");
            }
            Console.Write((scenario=="restored"?"":";")+scenario);
        }
    }
}
