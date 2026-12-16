"""Prepare immutable review input from objects, never from a candidate checkout."""
from hashlib import sha1, sha256
from pathlib import PurePosixPath
import re

INSTRUCTIONS = '.github/native-review.md'
OID = re.compile(r'[0-9a-f]{40}\Z')
RAW_ENTRY = re.compile(
    rb':([0-7]{6}) ([0-7]{6}) ([0-9a-f]{40}) ([0-9a-f]{40}) (A|D|M|R\d{1,3})\Z')
REGULAR = {b'100644', b'100755'}
ZERO = b'0' * 40
MAX_FILES = 300
MAX_TREE_ENTRIES = 20000
MAX_BLOB = 1 << 20
DIFF_OPTIONS = ('--no-ext-diff', '--no-textconv', '--no-color', '--ignore-submodules=none')


class ScopeError(ValueError):
    pass


def need(condition, reason):
    if not condition:
        raise ScopeError(reason)


def path(value):
    need(type(value) is str and 0 < len(value) <= 400 and '\\' not in value
         and all(32 <= ord(ch) and ord(ch) != 127 for ch in value), 'invalid repository path')
    logical = PurePosixPath(value)
    need(not logical.is_absolute() and logical.parts and '..' not in logical.parts
         and logical.as_posix() == value, 'invalid repository path')
    return value


def blob(git, oid):
    need(type(oid) is str and OID.fullmatch(oid), 'invalid blob identity')
    size = git('--no-replace-objects', 'cat-file', '-s', oid).strip()
    need(size.isdigit() and len(size) <= 7 and int(size) <= MAX_BLOB, 'oversized source blob')
    raw = git('--no-replace-objects', 'cat-file', 'blob', oid)
    header = f'blob {len(raw)}\0'.encode()
    need(len(raw) == int(size) and sha1(header + raw, usedforsecurity=False).hexdigest() == oid,
         'source does not match Git blob')
    try:
        need(b'\0' not in raw, 'nontext source')
        return raw.decode('utf-8')
    except UnicodeError as error:
        raise ScopeError('non-UTF8 source') from error


def context(git, revision, filename):
    need(type(revision) is str and OID.fullmatch(revision), 'invalid context revision')
    path(filename)
    row = git('--no-replace-objects', '--literal-pathspecs', 'ls-tree', '-z', revision, '--', filename)
    meta, sep, name = row.partition(b'\t')
    mode, kind, oid = (meta.split(b' ') + [b''] * 3)[:3]
    need(sep and name == filename.encode() + b'\0' and mode in REGULAR and kind == b'blob',
         'context must be exactly one regular Git blob')
    return blob(git, oid.decode())


def catalog(git, revision):
    """Discover all immutable text-candidate paths, including unchanged context."""
    need(type(revision) is str and OID.fullmatch(revision), 'invalid catalog revision')
    raw = git('--no-replace-objects', 'ls-tree', '-r', '-z', revision)
    rows = raw.split(b'\0')
    need(rows.pop() == b'' and len(rows) <= MAX_TREE_ENTRIES, 'oversized or truncated source tree')
    entries = {}
    for row in rows:
        meta, separator, name = row.partition(b'\t')
        parts = meta.split(b' ')
        need(separator and len(parts) == 3, 'invalid source tree record')
        mode, kind, oid = parts
        name = path(name.decode())
        need(name not in entries and OID.fullmatch(oid.decode()), 'duplicate or invalid source tree record')
        entries[name] = oid.decode() if mode in REGULAR and kind == b'blob' else None
    return entries



def discover(git, base, head):
    """Accept an object-only Git reader in the trusted repository."""
    need(all(type(oid) is str and OID.fullmatch(oid) for oid in (base, head)) and base != head,
         'exact distinct base and head commits required')
    common = git('--no-replace-objects', 'merge-base', '--all', base, head).strip().decode()
    need(OID.fullmatch(common), 'cannot identify one merge base')
    raw, boundary, diff = git('--no-replace-objects', 'diff', *DIFF_OPTIONS, '--raw', '-z', '--no-abbrev',
                              '--binary', '--find-renames', common, head, '--').partition(b'\0\0')
    fields = raw.split(b'\0')
    need(boundary and 0 < len(fields) <= 3 * MAX_FILES, 'empty or oversized review inventory')
    entries, seen = [], set()
    fields = iter(fields)
    for record in fields:
        match = RAW_ENTRY.fullmatch(record)
        need(match, 'unsupported raw change')
        old_mode, new_mode, old_oid, new_oid, code = match.groups()
        need((old_mode in REGULAR if code != b'A' else old_mode == b'000000')
             and (new_mode in REGULAR if code != b'D' else new_mode == b'000000')
             and (old_oid == ZERO) == (code == b'A') and (new_oid == ZERO) == (code == b'D'),
             'change is not between regular Git blobs')
        first = next(fields, None)
        second = next(fields, None) if code.startswith(b'R') else first
        need(first is not None and second is not None, 'truncated review inventory')
        before, after = path(first.decode()), path(second.decode())
        need(after not in seen and len(entries) < MAX_FILES, 'duplicate or oversized changed path inventory')
        seen.add(after)
        entries.append({'path': after, 'previous_path': before if code.startswith(b'R') else None,
                        'old_blob': None if old_oid == ZERO else old_oid.decode(),
                        'new_blob': None if new_oid == ZERO else new_oid.decode(),
                        'old_mode': old_mode.decode(), 'new_mode': new_mode.decode(),
                        'change': chr(code[0])})
    need(0 < len(diff) <= MAX_BLOB and not re.search(
        rb'^(?:GIT binary patch|Binary files .+ differ)$', diff, re.MULTILINE),
        'empty, binary, or oversized review diff')
    # Git emits raw records and patch sections in the order of the same diff queue.
    headers, *sections = re.split(rb'^diff --git ', diff, flags=re.MULTILINE)
    need(not headers and len(sections) == len(entries), 'patch sections differ from Git inventory')
    patches = {}
    for item, section in zip(entries, sections):
        _, marker, patch = section.partition(b'\n@@ ')
        patches[item['path']] = ((marker[1:] + patch).removesuffix(b'\n')).decode('utf-8')
    instructions = context(git, base, INSTRUCTIONS)
    need(instructions.strip(), 'trusted review instructions are empty')
    return {
        'base_sha': base, 'head_sha': head, 'merge_base_sha': common,
        'diff_sha256': sha256(diff).hexdigest(), 'paths': sorted(entries, key=lambda row: row['path']),
        'source_catalog': {'base': catalog(git, common), 'head': catalog(git, head)},
        'trusted_instructions': instructions, 'untrusted_diff': diff.decode('utf-8'), 'patches': patches,
    }
