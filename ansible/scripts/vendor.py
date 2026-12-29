"""Build one reviewed collection or install the complete verified set offline."""

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import yaml
from ansible import __version__ as core_version


def pins(root: Path) -> dict[str, str]:
    requirements = yaml.safe_load((root / "requirements.yml").read_text())
    result = {}
    for item in requirements["collections"]:
        name, version = item["name"], item["version"]
        if (set(item) != {"name", "version"} or name in result
                or not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", name)
                or not re.fullmatch(r"\d+\.\d+\.\d+", version)):
            raise ValueError(f"Expected a unique, exact collection pin for {name}")
        result[name] = version
    if not result:
        raise ValueError("No collection pins")
    return result


def filename(name: str, version: str) -> str:
    return f"{name.replace('.', '-')}-{version}.tar.gz"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_metadata(info: dict, name: str, version: str) -> None:
    if (info["namespace"] + "." + info["name"], info["version"]) != (name, version):
        raise ValueError(f"Unexpected collection identity for {name} {version}")
    if info.get("dependencies"):
        raise ValueError(f"Review new dependencies of {name} before vendoring: {info['dependencies']}")


def check_archive(path: Path, name: str, version: str) -> None:
    with tarfile.open(path, "r:gz") as archive:
        manifest = archive.extractfile("MANIFEST.json")
        if manifest is None:
            raise ValueError(f"Missing manifest in {path}")
        check_metadata(json.load(manifest)["collection_info"], name, version)


def prepare_source(source: Path, name: str, version: str) -> str:
    metadata = source / "galaxy.yml"
    info = yaml.safe_load(metadata.read_text())
    repository = f"https://github.com/ansible-collections/{name}"
    if info["repository"].removesuffix(".git") != repository:
        raise ValueError(f"Unexpected upstream repository for {name}")
    # In community.general 13.5.2 only the omitted OpenNebula inventory plugin
    # uses this library (upstream PR #12302). Adjust the staged copy only.
    if (
        name == "community.general"
        and version.startswith("13.")
        and info.get("dependencies") == {"community.library_inventory_filtering_v1": ">=1.0.0"}
    ):
        plugins = source / "plugins"
        if (plugins / "inventory").exists() or any(
            b"library_inventory_filtering_v1" in path.read_bytes() for path in plugins.rglob("*.py")
        ):
            raise ValueError(f"Review inventory filtering before vendoring {name}")
        del info["dependencies"]
        metadata.write_text(yaml.safe_dump(info, sort_keys=False))
    check_metadata(info, name, version)
    return repository


def build(root: Path, name: str, version: str, commit: str) -> None:
    if pins(root).get(name) != version or not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError(f"Check requirements.yml and reviewed commit for {name} {version}")
    lock = root / "vendor/manifest.json"
    records = json.loads(lock.read_text()) if lock.exists() else {}
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "source"
        source.mkdir()
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
            archive.extractall(source, filter="data")
        repository = prepare_source(source, name, version)
        subprocess.run(["ansible-galaxy", "collection", "build", str(source),
                        "--output-path", tmp], check=True)
        artifact = Path(tmp) / filename(name, version)
        check_archive(artifact, name, version)
        records[name] = {
            "version": version, "repository": repository, "commit": commit,
            "ansible_core": core_version, "sha256": digest(artifact),
        }
        target = root / "vendor/collections" / artifact.name
        staged = target.with_suffix(".tmp")
        shutil.copyfile(artifact, staged)
        staged.replace(target)
        lock.with_suffix(".tmp").write_text(json.dumps(records, indent=2, sort_keys=True) + "\n")
        lock.with_suffix(".tmp").replace(lock)


def verify(root: Path) -> list[Path]:
    expected = pins(root)
    lock = root / "vendor/manifest.json"
    if not lock.is_file():
        raise ValueError("Missing vendor/manifest.json. See ansible/README.md for the refresh procedure.")
    records = json.loads(lock.read_text())
    if {name: item["version"] for name, item in records.items()} != expected:
        raise ValueError("Vendor manifest and requirements.yml disagree")
    directory = root / "vendor/collections"
    paths = {name: directory / filename(name, version) for name, version in expected.items()}
    if set(directory.glob("*.tar.gz")) != set(paths.values()):
        raise ValueError("Missing or unexpected vendored collection archive")
    for name, path in paths.items():
        item = records[name]
        if (item["repository"] != f"https://github.com/ansible-collections/{name}"
                or not re.fullmatch("[0-9a-f]{40}", item["commit"])
                or not item["ansible_core"]):
            raise ValueError(f"Invalid provenance for {name}")
        if path.is_symlink() or digest(path) != item["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {path.name}")
        check_archive(path, name, expected[name])
    return list(paths.values())


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    if sys.argv[1:] == ["install"]:
        try:
            artifacts = verify(root)
        except (ValueError, OSError, KeyError, tarfile.TarError) as exc:
            sys.exit(f"Collection verification failed: {exc}")
        subprocess.run(["ansible-galaxy", "collection", "install", "--offline",
                        "-p", "/opt/ansible/collections", *artifacts], check=True)
    elif len(sys.argv) == 5 and sys.argv[1] == "build":
        build(root, *sys.argv[2:])
    else:
        sys.exit("Expected install or build NAME VERSION COMMIT")
