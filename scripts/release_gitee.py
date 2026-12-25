"""Mirror an already synchronized, stable Signal Ledger tag to Gitee Releases."""
import argparse
import hashlib
import http.client
import json
import os
import re
import time
import uuid
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

if __package__:
    from .release_pack import REPO, local_files, version
else:
    from release_pack import REPO, local_files, version


API = f'/api/v5/repos/{REPO}/releases'
PENDING = '正在同步安装包和校验清单。'
AGENT = 'Signal-Ledger-Publisher'


class ReleaseError(Exception):
    pass


class TemporaryError(ReleaseError):
    pass


def retry(action, *args):
    for attempt in range(4):
        try:
            return action(*args)
        except (OSError, http.client.HTTPException, TemporaryError) as exc:
            if attempt == 3:
                reason = str(exc) if isinstance(exc, TemporaryError) else type(exc).__name__
                raise ReleaseError(f'Gitee {action.__name__} failed: {reason}') from None
            time.sleep(2 ** (attempt + 1))


def check_status(status, *, download=False):
    if status in (408, 409, 429) or status >= 500 or (download and status == 404):
        raise TemporaryError(f'HTTP {status}')
    if status not in ((200,) if download else (200, 201)):
        raise ReleaseError(f'Gitee HTTP {status}')


def multipart(file, start, end):
    yield start
    with file.open('rb') as stream:
        while data := stream.read(256 * 1024):
            yield data
    yield end


def api(method, path, fields=None, *, file=None):
    # No redirect handler here: only the fixed API host receives the token.
    headers = {'Authorization': 'token ' + os.environ['GITEE_ACCESS_TOKEN'].strip(),
               'User-Agent': AGENT}
    body = None
    if file is not None:
        boundary = uuid.uuid4().hex
        start = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{file.name}"'
                 '\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        end = f'\r\n--{boundary}--\r\n'.encode()
        headers['Content-Type'] = 'multipart/form-data; boundary=' + boundary
        headers['Content-Length'] = str(len(start) + file.stat().st_size + len(end))
        body = multipart(file, start, end)
    elif fields:
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
        body = urlencode(fields).encode()
    with closing(http.client.HTTPSConnection('gitee.com', timeout=180 if file else 30)) as conn:
        conn.request(method, API + path, body=body, headers=headers)
        response = conn.getresponse()
        if method == 'GET' and path.startswith('/tags/') and response.status == 404:
            return None
        check_status(response.status)
        try:
            return json.loads(response.read())
        except ValueError:
            raise TemporaryError('Invalid API response') from None


def download_url(tag, name):
    return f'https://gitee.com/{REPO}/releases/download/{tag}/{name}'


def verify_download(url, size, digest):
    # Public URLs may redirect to temporary CDN URLs. Never forward credentials.
    for _ in range(6):
        parts = urlsplit(url)
        if parts.scheme != 'https' or not parts.hostname or parts.username is not None or parts.port not in (443, None):
            raise ReleaseError('Invalid Gitee download redirect')
        with closing(http.client.HTTPSConnection(parts.hostname, timeout=90)) as conn:
            conn.request('GET', parts.path + ('?' + parts.query if parts.query else ''),
                         headers={'User-Agent': AGENT, 'Accept': 'application/octet-stream'})
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                url = urljoin(url, response.getheader('Location', ''))
                continue
            check_status(response.status, download=True)
            check = hashlib.sha256()
            count = 0
            while data := response.read(256 * 1024):
                count += len(data)
                if count > size:
                    raise ReleaseError('Unexpected Gitee download size')
                check.update(data)
            if count < size:
                raise TemporaryError('Incomplete Gitee download')
            if check.hexdigest() != digest:
                raise ReleaseError('Gitee attachment digest conflict; refusing to overwrite')
            return
    raise ReleaseError('Too many Gitee download redirects')


def ensure_release(tag, commit, fields):
    release = api('GET', f'/tags/{tag}')
    if release is None:
        # Gitee has no draft release here. Set final notes only after verification.
        release = api('POST', '', {**fields, 'target_commitish': commit, 'body': PENDING})
    if not isinstance(release, dict) or release.get('tag_name') != tag or release.get('name') != fields['name']:
        raise ReleaseError('Unexpected Gitee release or name conflict')
    # Git has checked the remote tag. Some API responses give a branch instead of a SHA.
    target = release.get('target_commitish')
    if target and re.fullmatch('[0-9a-f]{40}', target) and target != commit:
        raise ReleaseError('Gitee release commit conflict')
    if type(release.get('id')) is not int or release['id'] <= 0:
        raise ReleaseError('Missing Gitee release id')
    return release


def attachments(path, tag, dist, digests):
    rows = api('GET', path + '?per_page=100')
    result = set()
    if not isinstance(rows, list):
        raise ReleaseError('Invalid Gitee attachment list')
    for row in rows:
        name = row.get('name') if isinstance(row, dict) else None
        if name not in digests or name in result:
            raise ReleaseError('Unexpected or duplicate Gitee attachment')
        url = download_url(tag, name)
        if row.get('browser_download_url') != url or row.get('size') != (dist / name).stat().st_size:
            raise ReleaseError(f'Conflicting Gitee attachment: {name}')
        result.add(name)
    return result


def publish(tag, commit, dist, notes_file):
    version(tag)
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise ReleaseError('Expected full commit SHA')
    token = os.environ.get('GITEE_ACCESS_TOKEN', '').strip()
    if not token:
        raise ReleaseError('Missing GITEE_ACCESS_TOKEN')
    notes = notes_file.read_text(encoding='utf8').strip()
    if not notes or token in notes:
        raise ReleaseError('Invalid release notes')
    try:
        digests = {name: digest for name, (_, digest) in local_files(tag, dist).items()}
    except ValueError as exc:
        raise ReleaseError(str(exc)) from None
    fields = {'name': f'Signal Ledger {tag}', 'tag_name': tag, 'body': notes, 'prerelease': 'false'}
    release = retry(ensure_release, tag, commit, fields)
    path = f"/{release['id']}"
    assets = path + '/attach_files'

    def inventory():
        return attachments(assets, tag, dist, digests)

    def upload_missing(file):
        # A timeout does not mean the server dropped the POST. Reconcile before retrying.
        if file.name not in inventory():
            api('POST', assets, file=file)

    existing = retry(inventory)
    # Detect old, conflicting content before making any changes. Upload the manifest last.
    for name in sorted(digests, key=lambda n: n not in existing):
        file = dist / name
        if name not in existing:
            retry(upload_missing, file)
        retry(verify_download, download_url(tag, name), file.stat().st_size, digests[name])
        print(f'Verified Gitee attachment: {name}', flush=True)
    if retry(inventory) != set(digests):
        raise ReleaseError('Incomplete Gitee release')
    # A retry after all uploads but before the last PATCH must finish the notes.
    # Preserve any edits a maintainer made to an already published release.
    previous = (release.get('body') or '').strip()
    if previous in ('', PENDING) or release.get('prerelease') is True:
        result = retry(api, 'PATCH', path, fields)
        if result.get('tag_name') != tag or result.get('body', '').strip() != notes:
            raise ReleaseError('Gitee release notes were not saved')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    parser.add_argument('commit')
    parser.add_argument('dist_dir', type=Path)
    parser.add_argument('notes_file', type=Path)
    args = parser.parse_args()
    try:
        publish(args.tag, args.commit, args.dist_dir, args.notes_file)
    except ReleaseError as exc:
        raise SystemExit(str(exc)) from None
    except (ValueError, OSError, TypeError, AttributeError) as exc:
        # Remote responses and signed download URLs must never reach workflow logs.
        raise SystemExit(f'Invalid Gitee release input or response: {type(exc).__name__}') from None


if __name__ == '__main__':
    main()
