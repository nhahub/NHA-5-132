"""Unit tests for storage_service S3 backend with mocked boto3."""

import io
from unittest.mock import MagicMock

from starlette.datastructures import UploadFile

from app.services import storage_service


def test_s3_save_serve_and_delete(monkeypatch):
    mock_client = MagicMock()
    mock_client.generate_presigned_url.return_value = "https://s3.example.com/presigned"

    monkeypatch.setattr(storage_service.settings, "storage_backend", "s3")
    monkeypatch.setattr(storage_service.settings, "s3_bucket", "awsp-test-bucket")
    monkeypatch.setattr(storage_service.settings, "s3_prefix", "evidence/")
    monkeypatch.setattr(storage_service, "_get_s3_client", lambda: mock_client)

    # save_evidence_bytes
    backend, key, size = storage_service.save_evidence_bytes(101, b"img-bytes", ".jpg")
    assert backend == "s3"
    assert key.startswith("evidence/incident_101_")
    assert key.endswith(".jpg")
    assert size == len(b"img-bytes")
    mock_client.put_object.assert_called_once()
    put_kwargs = mock_client.put_object.call_args.kwargs
    assert put_kwargs["Bucket"] == "awsp-test-bucket"
    assert put_kwargs["ServerSideEncryption"] == "AES256"

    # save_evidence_upload
    mock_client.reset_mock()
    upload = UploadFile(filename="snap.png", file=io.BytesIO(b"png-data"))
    u_backend, u_key, _mt, u_size = storage_service.save_evidence_upload(102, upload)
    assert u_backend == "s3"
    assert u_key.startswith("evidence/incident_102_")
    assert u_size == len(b"png-data")
    assert mock_client.put_object.call_args.kwargs["ServerSideEncryption"] == "AES256"

    # serve_evidence_file -> 302 RedirectResponse
    resp = storage_service.serve_evidence_file("s3", key, "image/jpeg")
    assert resp.status_code == 302
    assert resp.headers["location"] == "https://s3.example.com/presigned"
    mock_client.generate_presigned_url.assert_called_once_with(
        "get_object",
        Params={"Bucket": "awsp-test-bucket", "Key": key},
        ExpiresIn=300,
    )

    # delete_evidence
    storage_service.delete_evidence("s3", key)
    mock_client.delete_object.assert_called_once_with(Bucket="awsp-test-bucket", Key=key)
