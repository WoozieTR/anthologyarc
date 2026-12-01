#!/usr/bin/env python3
"""Stage an upstream release on ARC without changing its runtime or executing upstream code."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.request

root = Path(sys.argv[1]).resolve()
def git(*args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()
def read(path):
    p = root / path
    if not p.is_file() or p.is_symlink():
        raise RuntimeError("Expected regular file: " + path)
    return p.read_text(encoding="utf-8")
def write(path, value):
    read(path)
    (root / path).write_text(value, encoding="utf-8")
def update_once(path, old, new):
    s = read(path)
    if s.count(old) != 1:
        raise RuntimeError("Changed upstream format: " + path)
    write(path, s.replace(old, new))
def version(s):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", s):
        raise RuntimeError("Unsupported version: " + str(s))
    return tuple(map(int, s.split(".")))
def output(**values):
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            for key, val in values.items():
                f.write(f"{key}={val}\n")
def require_sha(s):
    if not re.fullmatch(r"[0-9a-f]{40}", s):
        raise RuntimeError("Invalid SHA")
    return s

base = require_sha(git("rev-parse", "HEAD"))
if git("status", "--porcelain"):
    raise RuntimeError("Candidate checkout not clean")
old = json.loads(read("manifest.json"))
expected_base = os.getenv("EXPECTED_BASE")
expected_upstream = os.getenv("EXPECTED_UPSTREAM")
expected_tree = os.getenv("EXPECTED_TREE")
if expected_base and base != require_sha(expected_base):
    raise RuntimeError("ARC moved during validation")
if expected_upstream:
    upstream = require_sha(expected_upstream)
    git("fetch", "--no-tags", "https://github.com/falsisdev/anthology.git", upstream)
    git("read-tree", "--reset", "-u", upstream)
    new = json.loads(read("manifest.json"))
    tag = "v" + new["version"]
else:
    request = urllib.request.Request("https://api.github.com/repos/falsisdev/anthology/releases/latest", headers={"Accept": "application/vnd.github+json", "User-Agent": "ARC-release-sync"})
    with urllib.request.urlopen(request, timeout=30) as response:
        release = json.load(response)
    tag = release["tag_name"]
    if release.get("draft") or release.get("prerelease") or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise RuntimeError("Not a supported stable release")
    if version(tag[1:]) <= version(old["version"]):
        output(update="false")
        print("Already current:", old["version"])
        sys.exit(0)
    git("fetch", "--no-tags", "https://github.com/falsisdev/anthology.git", "refs/tags/" + tag)
    upstream = require_sha(git("rev-parse", "FETCH_HEAD^{commit}"))
    git("read-tree", "--reset", "-u", upstream)
    new = json.loads(read("manifest.json"))
if new["version"] != tag[1:] or version(new["version"]) <= version(old["version"]):
    raise RuntimeError("Release tag and manifest mismatch")
if json.loads(read("package.json"))["version"] != new["version"]:
    raise RuntimeError("Package version mismatch")
def index(manifest):
    result = {}
    for item in manifest["scrapers"]:
        key = item["id"]
        if not isinstance(key, str) or key in result or not isinstance(item.get("enabled"), bool):
            raise RuntimeError("Unexpected provider schema")
        result[key] = item
    return result
previous, current = index(old), index(new)
for key, item in current.items():
    item["enabled"] = previous.get(key, {}).get("enabled", False)
new["name"] = old["name"]
new["description"] = old["description"]
write("manifest.json", json.dumps(new, ensure_ascii=False, indent=2) + "\n")
removed = sorted(k for k in previous if previous[k]["enabled"] and k not in current)
print("Previously active IDs absent upstream:", removed)
# Keep fork-owned workflows, guidelines and offline build test; never import upstream workflows.
git("restore", "--source=" + base, "--staged", "--worktree", "--", ".github", "AGENTS.md", "scripts/test_build_exit_code.js")
build = read("build.js")
guard = "    if (!isWatch && failed > 0) process.exitCode = 1;"
if guard not in build:
    update_once("build.js", "    if (isWatch) {", guard + "\n\n    if (isWatch) {")
update_once("scripts/build_stremio_catalogs.js", 'name: "Anthology — Canlı TV"', 'name: "Anthology ARC — Canlı TV"')
stremio = json.loads(read("stremio/manifest.json"))
stremio["name"] = "Anthology ARC — Canlı TV"
write("stremio/manifest.json", json.dumps(stremio, ensure_ascii=False, indent=2) + "\n")
readme = read("README.md")
active = sum(x["enabled"] for x in current.values())
write("README.md", f"> Anthology ARC: upstream {tag}; {active} enabled providers. Runtime files are upstream originals.\n\n" + readme)
git("add", "--", "manifest.json", "build.js", "scripts/build_stremio_catalogs.js", "stremio/manifest.json", "README.md")
git("diff", "--cached", "--exit-code", upstream, "--", "src/", "providers/", "config.js", "config.json", "package.json", "package-lock.json")
git("diff", "--cached", "--exit-code", base, "--", ".github")
tree = require_sha(git("write-tree"))
if expected_tree and tree != require_sha(expected_tree):
    raise RuntimeError("Candidate differs from validated tree")
git("-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com", "commit", "-m", "Sync original Anthology " + tag + " into ARC")
if git("rev-parse", "HEAD^{tree}") != tree:
    raise RuntimeError("Committed tree differs")
output(update="true", base=base, upstream=upstream, tree=tree)
print("Prepared", tag, upstream, tree)
