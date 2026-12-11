#!/usr/bin/env bash
# Release one module independently:  scripts/release_module.sh retrieval 1.1.0
set -euo pipefail
module="$1"; version="$2"
file="app/${module}/__init__.py"
[[ -f "$file" ]] || { echo "unknown module: $module"; exit 1; }
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "version must be semver"; exit 1; }
sed -i.bak "s/^__version__ = .*/__version__ = \"${version}\"/" "$file" && rm -f "$file.bak"
python -m pytest -q
git add "$file"
git commit -m "release(${module}): v${version}"
git tag -a "${module}/v${version}" -m "${module} v${version}"
echo "tagged ${module}/v${version} - push with: git push && git push origin ${module}/v${version}"
