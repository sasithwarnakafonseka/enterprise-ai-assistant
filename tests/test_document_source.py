"""DOCUMENT_SOURCE switch: local by default, any other source by one setting."""
import pytest

from app.core.config import Settings, get_settings
from app.ingestion.sources import LocalFolderSource, S3Source, build_source


@pytest.fixture
def settings(monkeypatch):
    def make(**env):
        for k in ("DOCUMENT_SOURCE", "S3_BUCKET", "NAS_PATH", "NAS_SMB_SERVER"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()
        return get_settings()
    yield make
    get_settings.cache_clear()


def test_default_is_local_and_ignores_other_configured_sources(settings, tmp_path):
    s = settings(S3_BUCKET="bank-knowledge", NAS_PATH=str(tmp_path))
    assert s.document_source == "local" and build_source() is None
    assert s.corpus_dirs() == [d for d in [s.documents_dir] if d.exists()]  # never the sync cache


def test_switch_selects_source(settings, tmp_path):
    settings(DOCUMENT_SOURCE="folder", NAS_PATH=str(tmp_path))
    assert isinstance(build_source(), LocalFolderSource)
    settings(DOCUMENT_SOURCE="s3", S3_BUCKET="b", S3_ENDPOINT_URL="http://127.0.0.1:1")
    assert isinstance(build_source(), S3Source)


def test_selected_source_without_settings_fails_clearly(settings):
    settings(DOCUMENT_SOURCE="smb")
    with pytest.raises(ValueError, match="NAS_SMB_SERVER"):
        build_source()


def test_unknown_source_rejected():
    with pytest.raises(Exception):
        Settings(document_source="ftp")
