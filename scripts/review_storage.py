"""Check access to the standard reviewer descriptor without reading credential data."""
from collections import deque
import ctypes as c
import errno
from functools import lru_cache
import os
from pathlib import Path
import pwd
import stat
import sys


class Unsafe(ValueError):
    pass


# Darwin's sys/acl.h: name, data, attributes, security and ownership mutations.
ACL_MUTATION = sum(1 << bit for bit in (2, 4, 5, 6, 8, 10, 12, 13))
ACL_DELETE, ACL_DELETE_CHILD = 1 << 4, 1 << 6
ACL_FILE_INHERIT, ACL_DIRECTORY_INHERIT, ACL_ONLY_INHERIT = (1 << n for n in (5, 6, 8))
ACL_EXTENDED, ACL_ALLOW, ACL_DENY = 0x100, 1, 2
ID_TYPE_UID, ID_TYPE_USERNAME = 0, 4


@lru_cache(maxsize=1)
def darwin_acl():
    lib = c.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
    pointer, integer = c.c_void_p, c.c_int
    for name, result, args in (
        ('acl_get_fd_np', pointer, (integer, integer)),
        ('acl_get_link_np', pointer, (c.c_char_p, integer)),
        ('acl_get_entry', integer, (pointer, integer, c.POINTER(pointer))),
        ('acl_get_tag_type', integer, (pointer, c.POINTER(integer))),
        ('acl_get_qualifier', pointer, (pointer,)),
        ('acl_get_permset_mask_np', integer, (pointer, c.POINTER(c.c_uint64))),
        ('acl_get_flagset_np', integer, (pointer, c.POINTER(pointer))),
        ('acl_get_flag_np', integer, (pointer, integer)),
        ('acl_free', integer, (pointer,)),
        ('mbr_uid_to_uuid', integer, (c.c_uint32, pointer)),
        ('mbr_uuid_to_id', integer, (pointer, c.POINTER(c.c_uint32), c.POINTER(integer))),
        ('mbr_identifier_to_uuid', integer, (integer, pointer, c.c_size_t, pointer)),
    ):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
    return lib


def acl_subject(lib, entry):
    subject = lib.acl_get_qualifier(entry)
    if not subject:
        raise Unsafe('cannot verify Darwin ACL ownership')
    try:
        return c.string_at(subject, 16)
    finally:
        lib.acl_free(subject)


def unrelated_named_user(lib, subject):
    uid, kind = c.c_uint32(), c.c_int(-1)
    if (lib.mbr_uuid_to_id(subject, c.byref(uid), c.byref(kind)) != 0 or kind.value != ID_TYPE_UID
            or uid.value in (os.getuid(), os.geteuid())):
        return False
    # UUID lookup can assign temporary IDs to unknown principals; confirm a real named user.
    try:
        name = os.fsencode(pwd.getpwuid(uid.value).pw_name)
    except KeyError:
        return False
    uuid = c.create_string_buffer(16)
    return lib.mbr_identifier_to_uuid(ID_TYPE_USERNAME, name, len(name), uuid) == 0 and uuid.raw == subject


def darwin_grants(item, trusted, *, creating=None):
    lib = darwin_acl()
    acl = (lib.acl_get_fd_np(item, ACL_EXTENDED) if isinstance(item, int)
           else lib.acl_get_link_np(os.fsencode(item), ACL_EXTENDED))
    if not acl:
        if c.get_errno() == errno.ENOENT:
            return 0, False
        raise Unsafe('cannot verify Darwin reviewer storage ACLs')
    try:
        trusted_uuids = set()
        for uid in trusted:
            uuid = c.create_string_buffer(16)
            if lib.mbr_uid_to_uuid(uid, uuid) != 0:
                raise Unsafe('cannot verify Darwin ACL ownership')
            trusted_uuids.add(uuid.raw)

        effective, inheritable = 0, False
        entry, position = c.c_void_p(), 0
        while True:
            c.set_errno(0)
            if lib.acl_get_entry(acl, position, c.byref(entry)) != 0:
                if c.get_errno() == errno.EINVAL:  # Darwin's end-of-list result.
                    return effective, inheritable
                raise Unsafe('cannot verify Darwin reviewer storage ACL entries')
            position = -1
            tag, mask, flags = c.c_int(), c.c_uint64(), c.c_void_p()
            if lib.acl_get_tag_type(entry, c.byref(tag)) != 0 or tag.value not in (ACL_ALLOW, ACL_DENY):
                raise Unsafe('cannot verify Darwin reviewer storage ACL entries')
            if tag.value == ACL_DENY and not creating:
                continue
            if tag.value == ACL_ALLOW and acl_subject(lib, entry) in trusted_uuids:
                continue
            if (lib.acl_get_permset_mask_np(entry, c.byref(mask)) != 0
                    or lib.acl_get_flagset_np(entry, c.byref(flags)) != 0):
                raise Unsafe('cannot verify Darwin reviewer storage ACL permissions')
            file_inherit, directory_inherit, inherit_only = (
                lib.acl_get_flag_np(flags, bit)
                for bit in (ACL_FILE_INHERIT, ACL_DIRECTORY_INHERIT, ACL_ONLY_INHERIT))
            if -1 in (file_inherit, directory_inherit, inherit_only):
                raise Unsafe('cannot verify Darwin reviewer storage ACL inheritance')
            if tag.value == ACL_DENY:
                # A deny can block rollback on the parent or be inherited by the new entry.
                inherits = file_inherit if creating == 'file' else directory_inherit
                blocks_cleanup = ((not inherit_only and mask.value & ACL_DELETE_CHILD)
                                  or (inherits and mask.value & ACL_DELETE))
                if blocks_cleanup and not unrelated_named_user(lib, acl_subject(lib, entry)):
                    raise Unsafe(f'reviewer storage ACL may prevent removing a newly created {creating}')
                continue
            if not inherit_only:
                effective |= mask.value
            inheritable |= bool(mask.value and (file_inherit or directory_inherit))
    finally:
        lib.acl_free(acl)


def check_acl(item, trusted, *, ancestor=False, creating=None):
    try:
        if sys.platform == 'darwin':
            grants, inherit = darwin_grants(item, trusted, creating=creating)
            if creating and inherit:
                raise Unsafe('reviewer storage parent has an inheritable ACL grant to another principal')
            if (grants & ACL_MUTATION if ancestor else grants):
                raise Unsafe('reviewer storage has an ACL grant that does not protect its custody')
        elif sys.platform == 'linux':
            # The POSIX ACL mask is represented by the group bits checked by callers.
            names = (os.listxattr(item) if isinstance(item, int)
                     else os.listxattr(item, follow_symlinks=False))
            if any(name.startswith('system.') and 'acl' in name
                   and name not in ('system.posix_acl_access', 'system.posix_acl_default') for name in names):
                raise Unsafe('cannot verify non-POSIX ACLs for standard reviewer storage')
        else:
            raise Unsafe('cannot verify standard reviewer storage access on this platform')
    except (OSError, AttributeError) as exc:
        raise Unsafe('cannot verify ACL metadata for standard reviewer storage') from exc


def safe_home(home):
    """Validate each actual path entry, including the names of any aliases."""
    if not home.is_absolute():
        raise Unsafe('HOME must be absolute')
    trusted = {0, os.getuid()}
    current = Path('/')
    pending = deque(home.parts[1:])
    links = 0

    def inspect(path, info):
        if info.st_uid not in trusted:
            raise Unsafe('standard reviewer storage has an untrusted ancestor or alias owner')
        if not stat.S_ISLNK(info.st_mode) and (
                not stat.S_ISDIR(info.st_mode)
                or (info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX)):
            raise Unsafe('standard reviewer storage has a writable non-sticky ancestor or an invalid directory')
        check_acl(path, trusted, ancestor=True)

    inspect(current, current.lstat())
    while pending:
        part = pending.popleft()
        if part == '..':
            current = current.parent
            continue
        path = current / part
        info = path.lstat()
        inspect(path, info)
        if stat.S_ISLNK(info.st_mode):
            links += 1
            if links > 40:
                raise Unsafe('too many aliases in the standard reviewer storage path')
            target = Path(os.readlink(path))
            if target.is_absolute():
                current = Path('/')
            pending.extendleft(reversed(target.parts[int(target.is_absolute()):]))
        else:
            current = path
    if current.lstat().st_uid != os.getuid():
        raise Unsafe('standard reviewer storage requires a home owned by the invoking user')
    return current
