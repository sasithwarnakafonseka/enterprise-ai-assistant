#!/usr/bin/env bash
# Release one module independently:
#   scripts/release_module.sh retrieval 1.2.0
#
# 1. validates the module name and that the new version is higher (semver)
# 2. bumps app/<module>/__init__.py
# 3. writes app/<module>/CHANGELOG.md from the commits that touched the module since its last tag
# 4. checks cross-module requirements still hold
# 5. runs the tests and refreshes the module table in README.md
# 6. commits and creates the tag <module>/v<version>
set -euo pipefail
cd "$(dirname "$0")/.."
module="${1:?usage: release_module.sh <module> <version>}"; version="${2:?usage: release_module.sh <module> <version>}"
file="app/${module}/__init__.py"
[[ -f "$file" ]] || { echo "unknown module: $module"; exit 1; }
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "version must be semver (X.Y.Z)"; exit 1; }
current="$(python -c "import ast,sys;print([ast.literal_eval(n.value) for n in ast.parse(open('$file').read()).body if isinstance(n,ast.Assign) and getattr(n.targets[0],'id','')=='__version__'][0])")"
python -c "import sys;sys.path.insert(0,'scripts');from module_versions import parse_version as p;sys.exit(0 if p('$version')>p('$current') else 1)" \
  || { echo "new version $version must be higher than current $current"; exit 1; }
git rev-parse -q --verify "refs/tags/${module}/v${version}" >/dev/null && { echo "tag ${module}/v${version} already exists"; exit 1; }

sed -i.bak "s/^__version__ = .*/__version__ = \"${version}\"/" "$file" && rm -f "$file.bak"
python scripts/module_versions.py changelog "$module" "$version"
python scripts/module_versions.py compat
python -m pytest -q
python scripts/module_versions.py readme
git add "$file" "app/${module}/CHANGELOG.md" README.md
git commit -m "release(${module}): v${version}"
git tag -a "${module}/v${version}" -m "${module} v${version}"
echo "released ${module} ${current} -> ${version}; push with: git push && git push origin ${module}/v${version}"
