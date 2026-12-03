"""Rewrite absolute paths in a log to paths relative to the repository: the repository root becomes `.` (so a path
reads as from proofs/lean), a plant's temporary copy becomes `<copy>`, the home directory `~`.
usage (module): from paths import rel;  rel(text) -> text"""
import os, re
LEAN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(LEAN))
HOME = os.path.expanduser('~')


def rel(text):
    text = re.sub(re.escape(LEAN) + r'/\.lake/plant-tmp/plant\.[A-Za-z0-9]+', '<copy>', text)
    text = re.sub(r'[^\s:"\']*/\.lake/plant-tmp/plant\.[A-Za-z0-9]+', '<copy>', text)
    text = text.replace(LEAN + '/', '').replace(LEAN, '.')
    text = text.replace(REPO + '/', '').replace(REPO, '<repo>')
    return text.replace(HOME, '~')
