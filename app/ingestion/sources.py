"""Document sources: where the bank's internal documents live.

* LocalFolderSource - a folder, including a NAS share already mounted on the host
  (NFS or SMB mount, e.g. /mnt/nas/knowledge). Recommended in production: the OS
  handles Kerberos/AD auth and the mount is read-only.
* SMBSource         - connects to a NAS directly over SMB 3 (no mount needed), with
  encryption and signing REQUIRED, using a read-only service account.
* S3Source          - Amazon S3, or a local S3-compatible MinIO for development.

Both expose the same two calls (`list_files`, `read_bytes`), so the sync job and
everything downstream do not care where a document came from.

Security:
* read-only: no source ever writes, renames or deletes on the share
* path containment: every path is resolved and must stay inside the configured root
  (no `..` escapes, no symlinks pointing outside)
* allow-listed extensions and a size cap per file
* hidden/system files and temp/lock files (~$x.docx, .DS_Store) are skipped
* credentials come from the environment / secret store, never from code or logs
"""
from __future__ import annotations

import os
import posixpath
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Protocol

ALLOWED_EXTENSIONS = {".md", ".txt", ".pdf", ".docx"}
MAX_FILE_BYTES = 25 * 1024 * 1024


@dataclass(frozen=True)
class SourceFile:
    rel_path: str      # POSIX path relative to the source root, e.g. "confidential/payments/arch.pdf"
    size: int
    mtime: float


class DocumentSource(Protocol):
    name: str

    def list_files(self) -> list[SourceFile]: ...
    def read_bytes(self, rel_path: str) -> bytes: ...


def _skip(name: str) -> bool:
    return name.startswith((".", "~$", "~", "#")) or name.lower() in {"thumbs.db", "desktop.ini"}


def _check_rel(rel_path: str) -> str:
    p = PurePosixPath(rel_path)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise PermissionError(f"path escapes the source root: {rel_path!r}")
    return str(p)


class LocalFolderSource:
    """A local folder or a mounted NAS share."""

    def __init__(self, root: str | Path, name: str = "local"):
        self.root = Path(root).expanduser().resolve()
        self.name = name
        if not self.root.is_dir():
            raise FileNotFoundError(f"source root not found: {self.root}")

    def _resolve(self, rel_path: str) -> Path:
        path = (self.root / _check_rel(rel_path)).resolve()
        if self.root not in path.parents:  # also catches symlinks pointing outside the share
            raise PermissionError(f"path escapes the source root: {rel_path!r}")
        return path

    def list_files(self) -> list[SourceFile]:
        out = []
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames[:] = [d for d in dirnames if not _skip(d)]
            for fn in filenames:
                full = Path(dirpath) / fn
                if _skip(fn) or full.suffix.lower() not in ALLOWED_EXTENSIONS or full.is_symlink():
                    continue
                st = full.stat()
                if st.st_size > MAX_FILE_BYTES:
                    continue
                out.append(SourceFile(full.relative_to(self.root).as_posix(), st.st_size, st.st_mtime))
        return sorted(out, key=lambda f: f.rel_path)

    def read_bytes(self, rel_path: str) -> bytes:
        path = self._resolve(rel_path)
        if path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("file too large")
        return path.read_bytes()


class SMBSource:
    """Direct SMB 3 connection to a NAS share: \\\\server\\share\\base_path."""

    def __init__(self, server: str, share: str, username: str, password: str, base_path: str = "",
                 port: int = 445, name: str = "nas"):
        import smbclient

        self.smb = smbclient
        self.server, self.share, self.name = server, share, name
        self.base = base_path.strip("/\\")
        # encrypt=True refuses servers that cannot encrypt (SMB 3 only); signing is required too
        smbclient.register_session(server, username=username, password=password, port=port,
                                   encrypt=True, require_signing=True, connection_timeout=15)

    def _unc(self, rel: str = "") -> str:
        parts = [p for p in (self.base, rel) if p]
        return f"\\\\{self.server}\\{self.share}" + ("\\" + "\\".join(parts).replace("/", "\\") if parts else "")

    def list_files(self) -> list[SourceFile]:
        out: list[SourceFile] = []

        def walk(rel: str) -> None:
            for entry in self.smb.scandir(self._unc(rel)):
                if _skip(entry.name) or entry.is_symlink():
                    continue
                child = posixpath.join(rel, entry.name) if rel else entry.name
                if entry.is_dir():
                    walk(child)
                elif Path(entry.name).suffix.lower() in ALLOWED_EXTENSIONS:
                    st = entry.stat()
                    if st.st_size <= MAX_FILE_BYTES:
                        out.append(SourceFile(child, st.st_size, st.st_mtime))

        walk("")
        return sorted(out, key=lambda f: f.rel_path)

    def read_bytes(self, rel_path: str) -> bytes:
        rel = _check_rel(rel_path)
        with self.smb.open_file(self._unc(rel), mode="rb", share_access="r") as fh:
            data = fh.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("file too large")
        return data


class S3Source:
    """Amazon S3 or any S3-compatible store (MinIO locally), read-only.

    * only list/get calls are made: give the assistant a read-only policy
      (s3:ListBucket + s3:GetObject on the bucket/prefix, nothing else)
    * TLS is required for every endpoint except a local one (localhost / 127.0.0.1)
    * keys are confined to the configured prefix; `..` and absolute keys are refused
    """

    def __init__(self, bucket: str, prefix: str = "", endpoint_url: str = "", region: str = "ap-south-1",
                 access_key_id: str = "", secret_access_key: str = "", name: str = "s3"):
        import boto3
        from botocore.config import Config

        local = endpoint_url.startswith(("http://127.0.0.1", "http://localhost", "http://minio"))
        if endpoint_url and not endpoint_url.startswith("https://") and not local:
            raise ValueError("S3 endpoint must use https (plain http only for a local MinIO)")
        self.bucket, self.name = bucket, name
        self.prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""
        creds = {"aws_access_key_id": access_key_id, "aws_secret_access_key": secret_access_key} if access_key_id else {}
        self.s3 = boto3.client("s3", endpoint_url=endpoint_url or None, region_name=region,
                               config=Config(retries={"max_attempts": 3, "mode": "standard"},
                                             connect_timeout=5, read_timeout=30,
                                             s3={"addressing_style": "path" if endpoint_url else "auto"}),
                               **creds)

    def list_files(self) -> list[SourceFile]:
        out = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self.prefix):
            for obj in page.get("Contents", []):
                rel = obj["Key"][len(self.prefix):]
                name = rel.rsplit("/", 1)[-1]
                if (not rel or rel.endswith("/") or any(_skip(p) for p in rel.split("/"))
                        or Path(name).suffix.lower() not in ALLOWED_EXTENSIONS or obj["Size"] > MAX_FILE_BYTES):
                    continue
                out.append(SourceFile(rel, obj["Size"], obj["LastModified"].timestamp()))
        return sorted(out, key=lambda f: f.rel_path)

    def read_bytes(self, rel_path: str) -> bytes:
        rel = _check_rel(rel_path)
        obj = self.s3.get_object(Bucket=self.bucket, Key=self.prefix + rel)
        if obj["ContentLength"] > MAX_FILE_BYTES:
            raise ValueError("file too large")
        return obj["Body"].read(MAX_FILE_BYTES + 1)


class LevelFoldersSource:
    """Only the access-level sub-folders of a folder (public/, internal/, confidential/, restricted/).

    Used for DOCUMENT_SOURCE=local: files at the top of DOCUMENTS_DIR carry their own front matter and are
    read directly; files dropped into a level folder (any md, txt, pdf, docx) are parsed and classified
    by the folder exactly like a NAS share.
    """

    LEVELS = ("public", "internal", "confidential", "restricted")

    def __init__(self, root: str | Path, name: str = "local-folders"):
        self.inner = LocalFolderSource(root, name=name)
        self.name = name

    def list_files(self) -> list[SourceFile]:
        return [f for f in self.inner.list_files() if "/" in f.rel_path and f.rel_path.split("/")[0] in self.LEVELS]

    def read_bytes(self, rel_path: str) -> bytes:
        if rel_path.split("/")[0] not in self.LEVELS:
            raise PermissionError("only access-level folders are read")
        return self.inner.read_bytes(rel_path)


def build_source() -> DocumentSource | None:
    """The source chosen by DOCUMENT_SOURCE. None for `local` (DOCUMENTS_DIR is indexed directly, no sync)."""
    from app.core.config import get_settings

    s = get_settings()
    kind = s.document_source
    if kind == "local":
        return None
    missing = {"s3": not s.s3_bucket, "smb": not (s.nas_smb_server and s.nas_smb_share),
               "folder": not s.nas_path}[kind]
    if missing:
        need = {"s3": "S3_BUCKET", "smb": "NAS_SMB_SERVER and NAS_SMB_SHARE", "folder": "NAS_PATH"}[kind]
        raise ValueError(f"DOCUMENT_SOURCE={kind} needs {need} (see .env.example)")
    if kind == "s3":
        return S3Source(s.s3_bucket, s.s3_prefix, s.s3_endpoint_url, s.s3_region, s.s3_access_key_id,
                        s.s3_secret_access_key, name=f"s3:{s.s3_bucket}")
    if kind == "smb":
        return SMBSource(s.nas_smb_server, s.nas_smb_share, s.nas_smb_username, s.nas_smb_password,
                         s.nas_smb_base_path, s.nas_smb_port)
    return LocalFolderSource(s.nas_path, name="nas-mount")
