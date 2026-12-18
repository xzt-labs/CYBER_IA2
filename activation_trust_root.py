"""Load the audit-skill promotion public key from a deployment-owned trust file.

This is a deployment bootstrap boundary, not a secret manager and not a defense
against compromise of the application process or host administrator.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path


class ActivationTrustRootError(ValueError):
    """The deployment trust-root file is absent, unsafe or malformed."""


def load_activation_public_key(path: str | os.PathLike[str], *, expected_owner_uid: int) -> bytes:
    """Read exactly 32 raw Ed25519 public-key bytes from a protected absolute path.

    Every path component is opened without following symlinks. Parent directories
    must be owned by root or the expected owner and not group/world-writable.
    The final file must be owned by expected_owner_uid, regular, single-linked,
    not group/world-writable and exactly 32 bytes. The deployment must keep the
    application identity unprivileged and provision the file out of band.
    """
    if isinstance(expected_owner_uid, bool) or not isinstance(expected_owner_uid, int) or expected_owner_uid < 0:
        raise ActivationTrustRootError("expected_owner_uid must be a non-negative integer.")
    candidate = Path(path)
    if not candidate.is_absolute() or ".." in candidate.parts or len(candidate.parts) < 2:
        raise ActivationTrustRootError("Trust-root path must be an absolute normalized file path.")

    directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    file_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY") or os.open not in getattr(os, "supports_dir_fd", set()):
        raise ActivationTrustRootError("Platform lacks safe descriptor-relative path opening.")

    descriptors: list[int] = []
    try:
        current_fd = os.open(candidate.anchor, directory_flags)
        descriptors.append(current_fd)
        root_stat = os.fstat(current_fd)
        if not stat.S_ISDIR(root_stat.st_mode) or root_stat.st_mode & 0o022:
            raise ActivationTrustRootError("Filesystem root directory permissions are unsafe.")

        parts = candidate.parts[1:]
        for component in parts[:-1]:
            current_fd = os.open(component, directory_flags, dir_fd=current_fd)
            descriptors.append(current_fd)
            info = os.fstat(current_fd)
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, expected_owner_uid)
                    or info.st_mode & 0o022):
                raise ActivationTrustRootError("Trust-root parent directory ownership or permissions are unsafe.")

        file_fd = os.open(parts[-1], file_flags, dir_fd=current_fd)
        descriptors.append(file_fd)
        info = os.fstat(file_fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != expected_owner_uid
                or info.st_mode & 0o022 or info.st_nlink != 1 or info.st_size != 32):
            raise ActivationTrustRootError("Trust-root file ownership, type, links, permissions or size are unsafe.")
        value = os.read(file_fd, 33)
        if len(value) != 32:
            raise ActivationTrustRootError("Trust-root file must contain exactly 32 raw bytes.")
        return value
    except ActivationTrustRootError:
        raise
    except OSError as error:
        raise ActivationTrustRootError("Unable to safely open deployment trust-root file.") from error
    finally:
        for descriptor in reversed(descriptors):
            try:
                os.close(descriptor)
            except OSError:
                pass


__all__ = ["ActivationTrustRootError", "load_activation_public_key"]
