"""Exercise local image rebuild, atomic promotion and first-launch verification."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from release.desktop import local_setup as setup


class LocalRebuild(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.file = self.root / 'setup-profile.json'
        self.saved = dict(mode='local-docker', port=56594, roles=['workbench'],
                          projectsDir=str(self.root / 'library'), mirror='tuna')
        self.file.write_text(json.dumps(self.saved))
        self.manifest = dict(version='1.0.0', applicationCommit='test', wheel='a.whl',
                             hindsightImage='local/sciauto-hindsight:1.1.0', roles={})
        for path, key in [('a.whl', 'wheelSHA256'), ('installation_check.py', 'installationCheckSHA256'),
                          ('docker-recipe/Dockerfile.hindsight', 'hindsightRecipeSHA256')]:
            target = self.root / path
            target.parent.mkdir(exist_ok=True)
            target.write_text('fixture')
            self.manifest[key] = setup.sha256_file(target)
        for role, name in setup.ROLE_DOCKERFILE.items():
            path = self.root / name
            path.write_text('FROM scratch')
            digest = setup.sha256_file(path)
            self.manifest['roles'][role] = dict(dockerfileSHA256=digest, inputSHA256=digest)
        (self.root / 'components.json').write_text(json.dumps(self.manifest))
        pair = self.root/'pair'
        pair.mkdir()
        for name in ('pair.json','host.pem'):
            (pair/name).write_text('fixture')
        self.mounts = self.enterContext(patch.object(setup, '_docker_mounts', return_value=(None, pair)))
        self.enterContext(patch.object(setup, '_is_port_reachable', return_value=False))
        self.commands = []
        self.build_env = []
        self.labels = {}
        self.enterContext(patch.object(setup, '_image_labels', side_effect=lambda cmd, name: self.labels.get(name,'')))
        self.enterContext(patch.object(setup, '_backup_tag', return_value=None))
        self.enterContext(patch.object(setup.subprocess,'run',side_effect=self.run_command))

    def run_command(self, cmd, **opts):
        self.commands.append(cmd)
        if 'build' in cmd:
            self.build_env.append(opts.get('env', setup.os.environ))
            tag = cmd[cmd.index('-t')+1]
            self.labels[tag] = 'test|' + cmd[cmd.index('--label')+1].split('=')[1]
        return subprocess.CompletedProcess(cmd, 0, stdout='{"ok":true,"checks":{"workbench":"ok"}}')

    def invoke(self, *args):
        argv = ['setup', 'configure', '--runtime', str(self.root), '--state', str(self.root),
                '--mode', 'local-docker','--docker-host','unix:///test','--build-from-source',*args]
        with patch.object(setup.sys,'argv',argv), redirect_stdout(io.StringIO()) as out:
            setup._cli()
        return json.loads(out.getvalue())

    def test_forced_build_all_preserves_pref_and_never_pulls_app(self):
        profile = self.invoke('--include-hindsight')
        for key in ('mirror','port','projectsDir'):
            self.assertEqual(profile[key], self.saved[key])
        self.assertEqual(profile['roles'], list(setup.CANONICAL_ROLES))
        self.assertEqual(profile['hindsightImage'], self.manifest['hindsightImage'])
        self.assertNotIn('hindsight', (self.root/'compose.active.json').read_text('utf8'))
        builds = [cmd for cmd in self.commands if 'build' in cmd]
        self.assertEqual(len(builds), 5)
        for cmd in builds:
            self.assertIn('--pull=false',cmd)
            self.assertIn('--no-cache',cmd)
            self.assertIn('-build-',cmd[cmd.index('-t')+1])
        self.assertEqual(self.commands[:5],builds)

    def test_local_build_ignores_remote_builder(self):
        remote = dict(BUILDKIT_HOST='tcp://remote', BUILDX_BUILDER='remote')
        with patch.dict(setup.os.environ, remote):
            self.invoke()
            self.assertEqual(len(self.build_env),4)
            for env in self.build_env:
                self.assertFalse(remote.keys() & env.keys())

    def test_missing_pair_aborts_before_build(self):
        for folder in (None, self.root/'incomplete'):
            self.mounts.return_value = (None,folder)
            with self.assertRaisesRegex(RuntimeError,'配对'):
                self.invoke()
            self.assertEqual(self.commands,[])
            self.assertEqual(json.loads(self.file.read_bytes()), self.saved)

    def test_refresh_does_not_drop_existing_pair(self):
        profile = self.invoke()
        self.mounts.return_value = (None,None)
        before = (self.root/'compose.active.json').read_bytes()
        with self.assertRaisesRegex(RuntimeError,'配对'):
            setup._refresh_docker_mounts(self.root,self.root,profile,self.manifest)
        self.assertEqual(before,(self.root/'compose.active.json').read_bytes())
        self.assertEqual(json.loads(self.file.read_bytes()),profile)

    def test_ordinary_install_accepts_unpaired_profile_only_when_optional(self):
        args = type('Flags',(),dict(apply_project='sciauto-desktop-42',runtime=self.root,
                                    docker_bin='docker',docker_host='unix:///test'))()
        for fields in ({}, {'hostPairDir':'pair'}, {'requireHostPair':True}):
            setup._check_installation(args, {**self.saved,**fields},'56594')
            self.assertEqual('--require-pair' in self.commands[-1],bool(fields))

    def test_optional_image_excluded_by_default(self):
        self.invoke()
        self.assertEqual(len([cmd for cmd in self.commands if 'build' in cmd]),4)

    def test_source_build_tag_separate_from_download(self):
        self.manifest["hindsightImage"] = "local/sciautomemory:1.1.0-source"
        (self.root/"components.json").write_text(json.dumps(self.manifest))
        profile = self.invoke("--include-memory")
        self.assertEqual(profile["hindsightImage"], self.manifest["hindsightImage"])
        self.assertEqual(len([cmd for cmd in self.commands if "build" in cmd]),5)
        self.assertNotIn(setup.MEMORY_TAG, [arg for cmd in self.commands for arg in cmd])

    def test_source_build_cannot_target_downloaded_tag(self):
        self.manifest["hindsightImage"] = setup.MEMORY_TAG
        (self.root/"components.json").write_text(json.dumps(self.manifest))
        with self.assertRaises(ValueError):
            self.invoke("--include-memory")
        self.assertEqual(self.commands, [])

    def test_bad_recipe_aborts_before_build(self):
        (self.root/'docker-recipe/Dockerfile.hindsight').write_text('wrong')
        with self.assertRaises(ValueError):
            self.invoke('--include-hindsight')
        self.assertEqual(self.commands,[])
        self.assertEqual(json.loads(self.file.read_bytes()), self.saved)

    def test_last_build_failure_does_not_promote(self):
        def fail(cmd, **opts):
            if 'build' in cmd and 'hindsight' in cmd[cmd.index('-f')+1]:
                raise subprocess.CalledProcessError(1,cmd)
            return self.run_command(cmd, **opts)
        with patch.object(setup.subprocess,'run', side_effect=fail), self.assertRaises(subprocess.CalledProcessError):
            self.invoke('--include-hindsight')
        self.assertFalse(any('tag' in cmd for cmd in self.commands))
        self.assertEqual(json.loads(self.file.read_bytes()),self.saved)

    def test_check_failure_keeps_pending_compose_for_next_start(self):
        profile = self.invoke()
        args = type('Flags',(),dict(apply_project='sciauto-desktop-42',runtime=self.root,
                                    docker_bin='docker',docker_host='unix:///test'))()
        def fail(cmd, **opts):
            if str(self.root/'installation_check.py') in cmd:
                raise subprocess.CalledProcessError(1,cmd)
            return self.run_command(cmd, **opts)
        with patch.object(setup.subprocess,'run',side_effect=fail), self.assertRaises(subprocess.CalledProcessError):
            setup._apply_docker(args,self.root,profile)
        self.assertTrue(json.loads(self.file.read_bytes())['pendingCompose'])
        setup._apply_docker(args,self.root,profile)
        self.assertNotIn('pendingCompose',json.loads(self.file.read_bytes()))
