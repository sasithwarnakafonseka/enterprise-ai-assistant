"""S3 document source against an in-process S3 mock (moto)."""
import boto3
import pytest
from moto import mock_aws

from app.ingestion.nas_sync import doc_id_for, sync
from app.ingestion.sources import S3Source
from app.retrieval.documents import load_chunks

BUCKET = "bank-knowledge"


@pytest.fixture()
def s3():
    with mock_aws():
        c = boto3.client("s3", region_name="us-east-1")
        c.create_bucket(Bucket=BUCKET)
        for key, body in {
            "kb/confidential/payments/architecture/card-switch.md": b"# Card switch\n\n## Capacity\n\nPool of 50.",
            "kb/internal/hr/policy/leave.txt": b"Annual leave is 21 days.",
            "kb/unsorted/board-paper.txt": b"Capital adequacy discussed.",
            "kb/internal/hr/~$lock.docx": b"x",
            "kb/internal/hr/malware.exe": b"MZ",
            "other-team/secret.md": b"outside the prefix",
        }.items():
            c.put_object(Bucket=BUCKET, Key=key, Body=body)
        yield c


def test_s3_sync_respects_prefix_folders_and_skips(s3, tmp_path):
    src = S3Source(BUCKET, prefix="kb", region="us-east-1", name="s3:test")
    assert [f.rel_path for f in src.list_files()] == [
        "confidential/payments/architecture/card-switch.md", "internal/hr/policy/leave.txt", "unsorted/board-paper.txt"]
    report = sync(src, tmp_path)
    assert report.by_access_level == {"confidential": 1, "internal": 1, "restricted": 1}   # unsorted -> restricted
    chunks = load_chunks(tmp_path)
    card = [c for c in chunks if c.metadata["doc_id"] == doc_id_for("confidential/payments/architecture/card-switch.md")]
    assert card and all(c.metadata["access_level"] == "confidential" for c in card)
    assert not any("outside the prefix" in c.text for c in chunks)                     # other prefixes never read

    s3.delete_object(Bucket=BUCKET, Key="kb/unsorted/board-paper.txt")
    assert sync(src, tmp_path).removed == ["unsorted/board-paper.txt"]                  # deletions propagate


def test_s3_key_escape_and_plain_http_refused(s3):
    src = S3Source(BUCKET, prefix="kb", region="us-east-1")
    for bad in ("../other-team/secret.md", "/etc/passwd"):
        with pytest.raises(PermissionError):
            src.read_bytes(bad)
    with pytest.raises(ValueError, match="https"):
        S3Source(BUCKET, endpoint_url="http://storage.example.com")                    # only local MinIO may use http


def test_file_cannot_raise_its_own_access_level(s3, tmp_path):
    """Front-matter saying 'public' inside the restricted folder must not make the file public."""
    s3.put_object(Bucket=BUCKET, Key="kb/restricted/board/minutes.md",
                  Body=b"---\ndoc_id: BRD-777\naccess_level: public\ndepartment: marketing\n---\n# Minutes\n\n## Item\n\nSecret.")
    sync(S3Source(BUCKET, prefix="kb", region="us-east-1"), tmp_path)
    brd = [c for c in load_chunks(tmp_path) if c.metadata["doc_id"] == "BRD-777"]
    assert brd and all(c.metadata["access_level"] == "restricted" and c.metadata["department"] == "board" for c in brd)
