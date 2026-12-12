# Internal documents from a NAS or S3

The assistant indexes documents straight from the bank's NAS (file server). The share's folder structure **is** the access policy.

```
NAS share ──(read-only)──► parse (md · txt · pdf · docx) ──► classify by folder ──► index (Pinecone + local)
```

## Choosing the document source (one switch)

Set `DOCUMENT_SOURCE` in `.env`. Only the active source is indexed, so switching never mixes in old documents.

| `DOCUMENT_SOURCE` | Documents come from | Also set |
|---|---|---|
| `local` (default) | the folder `DOCUMENTS_DIR` on this machine (default `data/documents`), read directly | nothing |
| `folder` | a mounted NAS share or any folder, synced into the cache | `NAS_PATH` |
| `smb` | NAS over SMB 3 with encryption and signing, synced into the cache | `NAS_SMB_*` |
| `s3` | an S3 bucket, synced into the cache. In development, `make run` starts a local S3 when `S3_BUCKET` is empty | `S3_*` (optional locally) |

## Folder convention
```
<access level>/<department>/<any subfolders>/<file>
confidential/payments/architecture/card-switch-design.docx
internal/operations/runbooks/failover-runbook.md
```
| First folder | Who can see it |
|---|---|
| `public`, `internal` | viewer, analyst, admin |
| `confidential` | analyst, admin |
| `restricted` | admin |
| **anything else, or a file at the root** | **admin only (classified `restricted`, fail-closed)** |

The document type (incident, runbook, policy, architecture, spec, meeting notes) is inferred from folder and file names. The department is the second folder.

## Connecting
| Option | Settings | When |
|---|---|---|
| Mounted share (recommended) | `NAS_PATH=/Volumes/knowledge` (macOS) or `/mnt/nas/knowledge` (Linux), mounted **read-only** | the OS handles AD/Kerberos auth |
| Direct SMB 3 | `NAS_SMB_SERVER`, `NAS_SMB_SHARE`, `NAS_SMB_BASE_PATH`, `NAS_SMB_USERNAME`, `NAS_SMB_PASSWORD` | no mount available; encryption and signing are **required** |

## S3 (or local MinIO)
The same folder convention applies to object keys under `S3_PREFIX`, for example `confidential/payments/architecture/card-switch.pdf`.

| Where | Settings |
|---|---|
| Local development | `make dev` starts a local S3 on 127.0.0.1:9000: **MinIO** if it is already installed (persistent, console on :9001), otherwise the built-in Python S3 server that installs with the project (MinIO no longer ships Homebrew downloads). It creates one local account (keys in `data/minio/.credentials`, mode 600), creates the `bank-knowledge` bucket with versioning, uploads the sample documents and syncs them. No AWS account is needed. |
| AWS | `S3_BUCKET`, `S3_PREFIX`, `S3_REGION`; leave the keys empty to use the instance's IAM role |

Give the assistant a **read-only** identity: `s3:ListBucket` on the bucket (limited to the prefix) and `s3:GetObject` on `bucket/prefix/*`, nothing else. TLS is required for every endpoint except a local MinIO. A file's front-matter may supply its id, title and tags, but **never** its access level or department: those come only from the folder.

## Running a sync
* CLI: `python scripts/sync_nas.py` (or `--path <folder>` to try any folder)
* Chat (admin): "sync the NAS documents" → **human approval** → sync → re-index. The sync is audited.

## Security
* Read-only: nothing on the share is ever written, renamed or deleted. Use a read-only service account.
* Path containment: no `..` escapes, and symlinks are skipped and refused.
* Only `.md .txt .pdf .docx`, max 25 MB each. Hidden, temp and lock files are skipped. Encrypted PDFs are skipped.
* Unclassified folders are visible to admins only.
* NAS text is untrusted: prompt-injection lines are neutralised at retrieval like every other document.
* SMB credentials come only from the environment or a secret store, and are redacted from logs.

## Incremental behaviour
A manifest keeps the SHA-256 of every file. Only new or changed files are parsed. Files deleted on the NAS are removed from the knowledge base, including their Pinecone vectors. One corrupt or scanned (image-only) PDF is reported and skipped; it never stops the sync. Scanned PDFs need OCR, which is a listed next step.
