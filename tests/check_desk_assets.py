"""Check Frappe includes in the same lexical scope that Desk serves."""

import hashlib
import re
import subprocess
import sys
from pathlib import Path

INCLUDE = re.compile(r"""{% include\s['"]([^'"]+)['"]\s%}""")
RAW = re.compile(r"^(\s*)({% include [^\n]+%})$", re.M)
VTABLE = "deeplinkerp_branding/public/vendor/vtable-1.26.9.min.js"
VTABLE_SHA256 = "e3b22d2f6b36ab06b6079c16935a917a057c2e9432fc60c98d157c9a6e3ffb6d"


def main():
	tool, *args = sys.argv[1:]
	files = subprocess.check_output(["git", "ls-files", "-z", "*.js", "*.mjs", "*.cjs", "*.vue", "*.scss"])
	assets = {name: Path(name).read_text() for name in files.decode().split("\0") if name}
	# This is an upstream minified distribution, not application source.
	if hashlib.sha256(assets.pop(VTABLE).encode()).hexdigest() != VTABLE_SHA256:
		sys.exit("Verify the upstream VTable version and its checksum before upgrading.")
	subprocess.run(["node", "--check", VTABLE], check=True)
	if tool == "prettier":
		return format_sources(assets, args)
	return lint_sources(assets, args)


def format_sources(assets, args):
	# Protect bare include lines from the JS parser. Format their targets separately.
	templates = {path for path, source in assets.items() if RAW.search(source)}
	status = subprocess.call(["prettier", *args, *sorted(assets.keys() - templates)])
	for path in sorted(templates):
		marked = RAW.sub(r"\1// DESK_INCLUDE \2", assets[path])
		formatted = subprocess.check_output(["prettier", "--stdin-filepath", path], text=True, input=marked)
		clean = formatted.replace("// DESK_INCLUDE ", "")
		if clean != assets[path]:
			print(f"Would reformat: {path}")
			if "--write" in args:
				Path(path).write_text(clean)
			status = 1
	return status


def lint_sources(assets, args):
	scripts = {name: text for name, text in assets.items() if name.endswith((".js", ".mjs", ".cjs"))}
	parents = {name for name, source in scripts.items() if INCLUDE.search(source)}
	included = {child for name in parents for child in INCLUDE.findall(scripts[name])}
	roots = parents - included
	standalone = sorted(scripts.keys() - parents - included)
	status = subprocess.call(["eslint", *args, *standalone])
	visited = set(standalone)
	for path in sorted(roots):
		source = scripts[path]
		visited.add(path)
		for _depth in range(5):
			paths = INCLUDE.findall(source)
			if not paths:
				break
			for child in paths:
				if child not in scripts and not (
					child.endswith(".css")
					and Path(child).resolve().is_relative_to(Path("deeplinkerp_branding").resolve())
				):
					sys.exit(f"Unexpected Desk include: {child}")
				visited.add(child)
			source = INCLUDE.sub(lambda match: Path(match[1]).read_text(), source)
		if INCLUDE.search(source):
			sys.exit(f"Too many include levels: {path}")
		code = subprocess.run(["eslint", *args, "--stdin", "--stdin-filename", path], text=True, input=source)
		status = max(status, code.returncode)
	if missing := scripts.keys() - visited:
		sys.exit(f"Unreachable Desk includes: {sorted(missing)}")
	return status


if __name__ == "__main__":
	sys.exit(main())
