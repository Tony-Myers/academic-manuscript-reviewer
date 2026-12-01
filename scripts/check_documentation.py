#!/usr/bin/env python3
"""Check repository-local Markdown destinations and heading anchors; no network."""
from pathlib import Path
import re
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]

def anchors(text):
    found = set()
    counts = {}
    for title in re.findall(r'^#{1,6}\s+(.+?)\s*#*\s*$', text, re.M):
        slug = re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
        n = counts.get(slug, 0)
        counts[slug] = n + 1
        found.add(slug + (f'-{n}' if n else ''))
    return found


def main():
    errors, checked = [], 0
    for path in sorted(ROOT.rglob('*.md')):
        if any(p in path.parts for p in ('.git', '.venv', '__pycache__', 'vendor', 'third_party')):
            continue
        text = path.read_text(encoding='utf-8')
        # Fenced command examples are not Markdown links.
        text = re.sub(r'```.*?```', '', text, flags=re.S)
        for target in re.findall(r'!?\[[^\]\n]*\]\(([^\n]+?)\)', text):
            target = target.strip().strip('<>')
            if re.match(r'^[a-z][a-z0-9+.-]*:', target, re.I):
                continue
            name, _, fragment = target.partition('#')
            destination = (path.parent / unquote(name)).resolve() if name else path
            checked += 1
            if not destination.exists():
                errors.append(f'{path.relative_to(ROOT)}: missing {target}')
            elif fragment and destination.is_file() and destination.suffix == '.md':
                if unquote(fragment) not in anchors(destination.read_text(encoding='utf-8')):
                    errors.append(f'{path.relative_to(ROOT)}: missing anchor {target}')
    for error in errors:
        print(error)
    print(f'{checked} local Markdown links checked; {len(errors)} errors.')
    return bool(errors)

if __name__ == '__main__':
    raise SystemExit(main())
