#!/usr/bin/env bash
# Gate for the DAO proposal files in this folder. Run it before every submission.
#
#   ./check-summaries.sh                   every file must be ready to submit: exit 1 on any finding
#   ./check-summaries.sh --allow-unfilled  for the repository: values still to fill (<...>) are listed, not failed
#   ./check-summaries.sh 23-open-swaps.md  check the named files only
#
# Fails on: a draft or status line in a title or summary (NNS/SNS summaries are permanent once
# submitted), a title over 256 bytes, a summary over 30,000 bytes or a URL over 2,048 characters
# (the limits in SNS governance's proposal.rs), and, unless --allow-unfilled, any <...> value left.
set -euo pipefail
cd "$(dirname "$0")" || exit 1
allow=0
files=()
for a in "$@"; do
  if [ "$a" = "--allow-unfilled" ]; then allow=1; else files+=("$a"); fi
done
if [ ${#files[@]} -eq 0 ]; then
  mapfile -t files < <(ls [0-9][0-9]-*.md | grep -v -- '-template-' | grep -v '^00-')
fi
python3 - "$allow" "${files[@]}" <<'PYEOF'
import re, sys
allow = sys.argv[1] == "1"
forbidden = re.compile(r"(?i)\b(draft|not (yet )?submitted|status\s*:|to ?do|tbd|wip|placeholder|do not submit|for review|pending decision)\b")
unfilled = re.compile(r"<(?:didc [^\n]*?|[^<>\n]{1,80})>")
bad = 0
for f in sys.argv[2:]:
    s = open(f).read()
    def section(name, lang):
        m = re.search(r"## " + re.escape(name) + r"\n\n```" + lang + r"\n(.*?)\n```", s, re.S)
        return m.group(1) if m else None
    title, url, summary = section("Title (submitted)", "text"), section("URL (submitted)", "text"), section("Summary (submitted)", "text")
    payload = section("Payload", "candid") or (re.search(r"```candid\n(.*?)\n```", s, re.S) or [None, None])[1]
    problems, todo = [], []
    if title is None or url is None or summary is None or payload is None:
        problems.append("missing a title, URL, summary or payload block")
    else:
        if len(title.encode()) > 256: problems.append(f"title {len(title.encode())} bytes > 256")
        if len(summary.encode()) > 30000: problems.append(f"summary {len(summary.encode())} bytes > 30000")
        if len(url) > 2048: problems.append(f"url {len(url)} characters > 2048")
        for name, text in (("title", title), ("summary", summary)):
            for line in text.splitlines():
                if forbidden.search(line): problems.append(f"{name} line not allowed: {line.strip()[:100]}")
        for name, text in (("title", title), ("url", url), ("summary", summary), ("payload", payload)):
            for m in unfilled.findall(text):
                if m == "<the title block>" or m == "<the summary block>": continue
                todo.append(f"{name}: {m}")
    if problems or (todo and not allow): bad += 1
    state = "FAIL" if problems or (todo and not allow) else "ok  "
    extra = f"  ({len(set(todo))} values to fill: {', '.join(sorted(set(t.split(': ',1)[1] for t in todo)))})" if todo else ""
    print(f"{state} {f}{extra}")
    for p in problems: print("     " + p)
print("FILES WITH FINDINGS", bad)
sys.exit(1 if bad else 0)
PYEOF
