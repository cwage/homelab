"""Exercise the image's installed collections and reject broken inputs offline."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from ansible.plugins.loader import become_loader, init_plugin_loader, lookup_loader

from scripts.vendor import pins, verify


ROOT = Path(__file__).resolve().parents[1]


class VendorTests(unittest.TestCase):
    def test_controller_plugins(self) -> None:
        # Import the packaged plugins and their helpers without using credentials.
        # The firewall uses the short name, so exercise its redirect too.
        init_plugin_loader()
        self.assertIsNotNone(become_loader.get("doas"))
        self.assertIsNotNone(lookup_loader.get("community.hashi_vault.vault_kv2_get"))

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
