"""Exercise the image's installed collections and reject broken inputs offline."""

import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from ansible.errors import AnsibleError
from ansible.plugins.loader import become_loader, init_plugin_loader, lookup_loader
from hvac.exceptions import Forbidden, InvalidPath

from scripts.vendor import check_metadata, pins, prepare_source, verify

ROOT = Path(__file__).resolve().parents[1]


class VendorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        init_plugin_loader()

    def test_doas(self) -> None:
        # The firewall uses the short name, so exercise its redirect too.
        doas = become_loader.get("doas")
        self.assertIsNotNone(doas)
        doas.set_options()
        self.assertFalse(doas.pipelining)
        self.assertTrue(doas.check_password_prompt(b"Password:"))

    def test_openbao_lookup(self) -> None:
        # Run the installed lookup without letting hvac discover credentials.
        lookup = lookup_loader.get("community.hashi_vault.vault_kv2_get")
        options = {
            "url": "https://bao.invalid",
            "engine_mount_point": "kv",
            "auth_method": "none",
            "validate_certs": True,
        }
        path = "fixtures/service"
        with patch("hvac.Client") as client:
            read = client.return_value.secrets.kv.v2.read_secret_version
            read.return_value = {"data": {"data": {"port": 8080}, "metadata": {"version": 3}}}
            (result,) = lookup.run([path], **options)
            self.assertEqual(client.call_args.kwargs["url"], options["url"])
            self.assertIs(client.call_args.kwargs["verify"], True)
            read.assert_called_once_with(path=path, mount_point="kv", version=None)
            self.assertEqual(result["secret"], {"port": 8080})
            self.assertEqual(result["metadata"]["version"], 3)

            for error in (Forbidden, InvalidPath):
                with self.subTest(error=error):
                    read.side_effect = error()
                    with self.assertRaises(AnsibleError) as raised:
                        lookup.run([path], **options)
                    self.assertIsInstance(raised.exception.__cause__, error)

    def test_gaming_archive(self) -> None:
        # ansible-doc alone won't catch a missing module_utils import.
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "profile"
            profile.mkdir()
            save = profile / "save"
            save.write_bytes(b"sample save")
            dest = Path(tmp) / "profile.tar.gz"
            args = {"path": str(profile), "dest": str(dest), "format": "gz", "mode": "0600"}
            subprocess.run([
                "ansible", "-i", "localhost,", "-c", "local", "localhost",
                "-e", f"ansible_python_interpreter={sys.executable}",
                "-m", "ansible.builtin.archive", "-a", json.dumps(args),
            ], check=True)
            with tarfile.open(dest, "r:gz") as archive:
                member = archive.extractfile("profile/save")
                assert member is not None
                self.assertEqual(member.read(), b"sample save")
            self.assertEqual(save.read_bytes(), b"sample save")
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)

    def test_inventory_dependency(self) -> None:
        name, version = "community.general", "13.5.2"
        library = "community.library_inventory_filtering_v1"
        info = {
            "namespace": "community", "name": "general", "version": version,
            "repository": f"https://github.com/ansible-collections/{name}",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plugins = root / "plugins"
            plugins.mkdir()
            metadata = root / "galaxy.yml"
            upstream = {**info, "dependencies": {library: ">=1.0.0"}}
            # Only the reduced source can omit this dependency. An archive
            # that still declares it must fail installation.
            with self.assertRaisesRegex(ValueError, "Review new dependencies"):
                check_metadata(upstream, name, version)
            metadata.write_text(yaml.safe_dump(upstream))
            prepare_source(root, name, version)
            self.assertEqual(yaml.safe_load(metadata.read_text()), info)

            metadata.write_text(yaml.safe_dump(upstream))
            (plugins / "example.py").write_text(f"import ansible_collections.{library}\n")
            with self.assertRaisesRegex(ValueError, "Review inventory filtering"):
                prepare_source(root, name, version)
            (plugins / "example.py").write_text("")
            (plugins / "inventory").mkdir()
            with self.assertRaisesRegex(ValueError, "Review inventory filtering"):
                prepare_source(root, name, version)

    def test_unreviewed_dependencies(self) -> None:
        library = "community.library_inventory_filtering_v1"
        for name, version, dependencies in (
            ("community.general", "13.5.2", {library: ">=2.0.0"}),
            ("community.general", "13.5.2", {library: ">=1.0.0", "other.lib": "*"}),
            ("community.general", "14.0.0", {library: ">=1.0.0"}),
            ("community.other", "13.5.2", {library: ">=1.0.0"}),
        ):
            with (
                self.subTest(name=name, version=version, dependencies=dependencies),
                tempfile.TemporaryDirectory() as tmp,
            ):
                metadata = {
                    "namespace": "community", "name": name.split(".")[1], "version": version,
                    "repository": f"https://github.com/ansible-collections/{name}",
                    "dependencies": dependencies,
                }
                (Path(tmp) / "galaxy.yml").write_text(yaml.safe_dump(metadata))
                with self.assertRaisesRegex(ValueError, "Review new dependencies"):
                    prepare_source(Path(tmp), name, version)

    def test_installed_collections(self) -> None:
        verify(ROOT)
        installed = subprocess.check_output(
            ["ansible-galaxy", "collection", "list", "--format", "json"]
        )
        expected = {name: {"version": version} for name, version in pins(ROOT).items()}
        self.assertEqual(json.loads(installed), {
            "/opt/ansible/collections/ansible_collections": expected,
        })

    def test_broken_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(ROOT / "requirements.yml", root / "requirements.yml")
            shutil.copytree(ROOT / "vendor", root / "vendor")
            archive = verify(root)[0]
            with archive.open("ab") as stream:
                stream.write(b"corrupted")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                verify(root)
            archive.rename(archive.with_suffix(".missing"))
            with self.assertRaisesRegex(ValueError, "Missing or unexpected"):
                verify(root)
            lock = root / "vendor/manifest.json"
            records = json.loads(lock.read_text())
            records.pop(next(iter(records)))
            lock.write_text(json.dumps(records))
            with self.assertRaisesRegex(ValueError, "requirements.yml"):
                verify(root)
