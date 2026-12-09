#!/usr/bin/env python3
"""Generate llms.txt from the README and check the public gift inventory."""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
OWNER = 'simongonzalezdc'
API = 'https://api.github.com'
EXCLUDED = {'resonant-field', 'resonant-gifts'}  # Theme and this index, respectively.
TOKEN = os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN') or ''
BACKOFF = (0, 2, 8)  # Seconds to wait before each attempt, so a 403 or 429 is tried three times.


class ApiRefused(OSError):
    """The GitHub API answered 403 or 429 on the last allowed attempt."""


def api(path):
    headers = {'Accept': 'application/vnd.github+json',
               'User-Agent': 'resonant-gifts-index-check'}
    if TOKEN:
        headers['Authorization'] = f'Bearer {TOKEN}'
    for attempt, pause in enumerate(BACKOFF):
        time.sleep(pause)
        request = Request(API + path, headers=headers)
        try:
            with urlopen(request, timeout=30) as response:
                # stdout keeps only the verdict lines; the budget line goes to the log.
                print(f'GitHub API {path}: {"GITHUB_TOKEN set" if TOKEN else "no GITHUB_TOKEN set"}; '
                      f'x-ratelimit-limit={response.headers.get("x-ratelimit-limit", "unknown")}',
                      file=sys.stderr)
                return json.load(response)
        except HTTPError as error:
            if error.code not in (403, 429):
                raise
            if attempt == len(BACKOFF) - 1:
                raise ApiRefused(refusal(error)) from error
            print(f'GitHub API answered {error.code} (attempt {attempt + 1} of {len(BACKOFF)}); '
                  f'retrying in {BACKOFF[attempt + 1]}s', file=sys.stderr)


def refusal(error):
    """Name the cause, the rate-limit budget in force, and the remedy."""
    headers = error.headers or {}
    limited = (error.code == 429 or headers.get('x-ratelimit-remaining') == '0'
               or 'retry-after' in headers)
    limit = headers.get('x-ratelimit-limit') or ('unknown' if TOKEN else '60')
    budget = f'budget {limit}/hour, {"GITHUB_TOKEN set" if TOKEN else "no GITHUB_TOKEN set"}'
    if limited:
        remedy = 'retry later' if TOKEN else 'set GITHUB_TOKEN to raise the budget'
    else:
        remedy = 'check that the token may read public repositories' if TOKEN else 'set GITHUB_TOKEN and retry'
    return (f'GitHub API refused the inventory read ({error.code}, {"rate limit" if limited else "forbidden"}; '
            f'{len(BACKOFF)} attempts; {budget}); {remedy}')


def rows(readme):
    table = readme.split('## The gifts\n', 1)[1].split('\n## ', 1)[0]
    pattern = r'^\| \[(resonant-[\w-]+)\]\((https://github\.com/[^)]+)\) \| (.*?) \| (.*?) \|$'
    result = re.findall(pattern, table, re.MULTILINE)
    if not result or len({row[0] for row in result}) != len(result):
        raise ValueError('README gift table is empty, malformed, or has duplicate names')
    return result


def generated_llms(readme, llms):
    entries = rows(readme)
    lines = []
    for name, url, description, sources in entries:
        # Keep the canonical source links accessible to plain-text consumers.
        sources = re.sub(r'\[([^]]+)\]\(([^)]+)\)', r'\1: \2', sources)
        lines.append(f'- {name} — {description} {url} (canonical source: {sources})')
    before, rest = llms.split('## The gifts\n', 1)
    _, after = rest.split('\n## Key facts', 1)
    before, replacements = re.subn(r'\b\d+ community gifts\b', f'{len(entries)} community gifts', before)
    if replacements != 1:
        raise ValueError('llms.txt must state the gift count exactly once')
    return before + '## The gifts\n\n' + '\n'.join(lines) + '\n\n## Key facts' + after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='regenerate llms.txt from the README')
    parser.add_argument('--description', help='override the live description for verification')
    args = parser.parse_args()
    readme = (ROOT / 'README.md').read_text()
    llms_path = ROOT / 'llms.txt'
    llms = llms_path.read_text()
    expected = generated_llms(readme, llms)
    if args.write:
        llms_path.write_text(expected)
        print('Regenerated llms.txt from README gift table')
        return
    entries = rows(readme)
    names = {entry[0] for entry in entries}
    listed = re.findall(r'^- (resonant-[\w-]+)\b', llms, re.MULTILINE)
    description = args.description if args.description is not None else api(f'/repos/{OWNER}/resonant-gifts')['description']
    count = len(entries)
    failures = []
    for label, value in [('README', readme), ('llms.txt', llms), ('description', description or '')]:
        matches = re.findall(r'\b(\d+) community gifts\b', value)
        if matches != [str(count)]:
            failures.append(f'{label} count {matches} != {count}')
    if llms != expected or len(listed) != count or set(listed) != names:
        failures.append('llms.txt differs from the README-generated index')
    repos = []
    page = 1
    while True:
        batch = api(f'/users/{OWNER}/repos?per_page=100&type=owner&page={page}')
        repos.extend(repo['name'] for repo in batch if repo['name'].startswith('resonant-') and not repo['private'])
        if len(batch) < 100:
            break
        page += 1
    actual = set(repos)
    if actual - EXCLUDED != names or not EXCLUDED <= actual:
        failures.append(f'public repository inventory differs: missing from README={sorted(actual - EXCLUDED - names)}, missing from GitHub={sorted(names - actual)}, missing exclusions={sorted(EXCLUDED - actual)}')
    print(f'README rows={count}; llms bullets={len(listed)}; public resonant repositories={len(actual)}; exclusions={len(EXCLUDED)}')
    if failures:
        for failure in failures:
            print('FAIL:', failure, file=sys.stderr)
        sys.exit(1)
    print(f'PASS: README, llms.txt, description and public repository inventory agree on {count} gifts')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        print(f'FAIL: {error}', file=sys.stderr)
        sys.exit(1)
