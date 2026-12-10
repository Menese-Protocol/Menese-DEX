# source tools/env.sh: the environment for the commands of VERIFICATION.md, after tools/setup.sh.
# Sets PATH (tools/bin, tools/test-venv/bin), MOPS_PACKAGES, POCKET_IC_BIN, and MOC when the release compiler is in
# tools/moc-release and MOC is not set already.
_r=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export PATH="$_r/tools/bin:$_r/tools/test-venv/bin:$PATH"
export MOPS_PACKAGES="$_r/tools/mops/packages"
export POCKET_IC_BIN="$_r/tools/bin/pocket-ic-server"
if [ -z "${MOC:-}" ] && [ -x "$_r/tools/moc-release/moc/bin/moc" ]; then export MOC="$_r/tools/moc-release/moc/bin/moc"; fi
unset _r
