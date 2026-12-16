import os
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import SimpleTestCase, TestCase, override_settings

from core.guide_registration import send_lot_to_database
from core.integrations.wasabi_storage import (
    WasabiConfigurationError,
    WasabiSettings,
    build_object_key,
    get_wasabi_settings,
    head_object_info,
    ping_wasabi_detail,
    sanitize_object_filename,
    upload_file,
)
from core.models import Guia, Lote, LoteDeGuia, ScanDocument, Status


class WasabiStorageUnitTests(SimpleTestCase):
    def test_sanitize_filename(self):
        self.assertEqual(sanitize_object_filename("Guia 1.pdf"), "Guia_1.pdf")

    def test_build_object_key_with_prefix(self):
        from core.integrations.wasabi_storage import WasabiSettings

        settings = WasabiSettings(
            enabled=True,
            access_key_id="a",
            secret_access_key="b",
            bucket="redentor",
            region="us-east-1",
            endpoint_url="https://s3.us-east-1.wasabisys.com",
            key_prefix="ged/",
            acl="private",
            upload_timeout=120,
        )
        key = build_object_key(lote_id=7, filename="scan.pdf", settings=settings)
        self.assertEqual(key, "ged/7/scan.pdf")

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "key",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "secret",
            "REDGED_WASABI_BUCKET": "bucket",
        },
        clear=False,
    )
    def test_get_settings_when_enabled(self):
        settings = get_wasabi_settings()
        self.assertIsNotNone(settings)
        self.assertEqual(settings.bucket, "bucket")

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "key",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "secret",
            "REDGED_WASABI_BUCKET": "bucket",
            "REDGED_WASABI_ENDPOINT_URL": "s3.us-west-1.wasabisys.com",
        },
        clear=False,
    )
    def test_endpoint_normalized_with_https(self):
        settings = get_wasabi_settings()
        self.assertEqual(settings.endpoint_url, "https://s3.us-west-1.wasabisys.com")

    @patch("core.integrations.wasabi_storage._s3_client")
    def test_ping_wasabi_detail_ok(self, mock_client_factory):
        client = MagicMock()
        mock_client_factory.return_value = client
        settings = WasabiSettings(
            enabled=True,
            access_key_id="a",
            secret_access_key="b",
            bucket="redentor",
            region="us-east-1",
            endpoint_url="https://s3.us-east-1.wasabisys.com",
            key_prefix="",
            acl="private",
            upload_timeout=120,
        )
        with patch.dict(os.environ, {"REDGED_WASABI_ENABLED": "1"}, clear=False):
            result = ping_wasabi_detail(settings=settings)
        self.assertTrue(result["ok"])
        client.head_bucket.assert_called_once_with(Bucket="redentor")

    @patch("core.integrations.wasabi_storage._s3_client")
    def test_ping_wasabi_detail_failure(self, mock_client_factory):
        client = MagicMock()
        client.head_bucket.side_effect = RuntimeError("denied")
        mock_client_factory.return_value = client
        settings = WasabiSettings(
            enabled=True,
            access_key_id="a",
            secret_access_key="b",
            bucket="redentor",
            region="us-east-1",
            endpoint_url="https://s3.us-east-1.wasabisys.com",
            key_prefix="",
            acl="private",
            upload_timeout=120,
        )
        with patch.dict(os.environ, {"REDGED_WASABI_ENABLED": "1"}, clear=False):
            result = ping_wasabi_detail(settings=settings)
        self.assertFalse(result["ok"])
        self.assertIn("denied", result["detail"])

    @patch("core.integrations.wasabi_storage._s3_client")
    def test_head_object_info_found(self, mock_client_factory):
        from datetime import datetime, timezone

        client = MagicMock()
        client.head_object.return_value = {
            "ContentLength": 4096,
            "LastModified": datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc),
        }
        mock_client_factory.return_value = client
        settings = WasabiSettings(
            enabled=True,
            access_key_id="a",
            secret_access_key="b",
            bucket="redentor",
            region="us-east-1",
            endpoint_url="https://s3.us-east-1.wasabisys.com",
            key_prefix="",
            acl="private",
            upload_timeout=120,
        )
        with patch.dict(os.environ, {"REDGED_WASABI_ENABLED": "1"}, clear=False):
            info = head_object_info("15/guia.pdf", settings=settings)
        self.assertTrue(info["exists"])
        self.assertEqual(info["content_length"], 4096)

    @patch("core.integrations.wasabi_storage._s3_client")
    def test_head_object_info_not_found(self, mock_client_factory):
        from botocore.exceptions import ClientError

        client = MagicMock()
        client.head_object.side_effect = ClientError(
            {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
        )
        mock_client_factory.return_value = client
        settings = WasabiSettings(
            enabled=True,
            access_key_id="a",
            secret_access_key="b",
            bucket="redentor",
            region="us-east-1",
            endpoint_url="https://s3.us-east-1.wasabisys.com",
            key_prefix="",
            acl="private",
            upload_timeout=120,
        )
        with patch.dict(os.environ, {"REDGED_WASABI_ENABLED": "1"}, clear=False):
            info = head_object_info("missing.pdf", settings=settings)
        self.assertFalse(info["exists"])

    @patch.dict(os.environ, {"REDGED_WASABI_ENABLED": "1"}, clear=False)
    def test_get_settings_missing_credentials_raises(self):
        for var in (
            "REDGED_WASABI_ACCESS_KEY_ID",
            "REDGED_WASABI_SECRET_ACCESS_KEY",
            "REDGED_WASABI_BUCKET",
        ):
            os.environ.pop(var, None)
        with self.assertRaises(WasabiConfigurationError):
            get_wasabi_settings()

    @patch("core.integrations.wasabi_storage._s3_client")
    def test_upload_file_calls_s3(self, mock_client_factory):
        from core.integrations.wasabi_storage import WasabiSettings

        client = MagicMock()
        mock_client_factory.return_value = client
        settings = WasabiSettings(
            enabled=True,
            access_key_id="a",
            secret_access_key="b",
            bucket="redentor",
            region="us-east-1",
            endpoint_url="https://s3.us-east-1.wasabisys.com",
            key_prefix="",
            acl="private",
            upload_timeout=120,
        )
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(b"%PDF-1.4\n")
            path = Path(tmp.name)
        try:
            key = upload_file(path, "9/guia.pdf", settings)
            self.assertEqual(key, "9/guia.pdf")
            client.upload_fileobj.assert_called_once()
        finally:
            path.unlink(missing_ok=True)


class SendLoteWasabiTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="wasabi-user", password="test-password"
        )
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)
        self.lote = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.GUIA_1, nome_do_lote="Lote Wasabi"
        )
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.media = override_settings(MEDIA_ROOT=Path(self.tempdir.name))
        self.media.enable()
        self.addCleanup(self.media.disable)
        registrada, _ = Status.objects.get_or_create(name="Registrada")
        self.guide = LoteDeGuia.objects.create(
            guia="9998887776",
            data_guia="2026-10-21",
            empresa="3",
            linha="803",
            carro="001",
            placa="ABC 1D23",
            matricula_motorista="1",
            nome_motorista="TESTE",
            lote=self.lote,
            status=registrada,
        )
        self.document = ScanDocument.objects.create(
            lote=self.lote,
            nome_original="guia-wasabi.pdf",
            guia_vinculada=self.guide,
        )
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.document.arquivo.save(
            "guia-wasabi.pdf",
            SimpleUploadedFile(
                "guia-wasabi.pdf", b"%PDF-1.4\nwasabi", content_type="application/pdf"
            ),
            save=True,
        )

    @patch.dict(os.environ, {"REDGED_WASABI_ENABLED": "0"}, clear=False)
    def test_send_lote_without_wasabi_unchanged(self):
        result = send_lot_to_database(self.lote, self.user)
        self.assertEqual(result["enviadas"], 1)
        self.assertEqual(result.get("wasabi_enviados", 0), 0)
        guia = Guia.objects.get(guia="9998887776")
        self.assertEqual(guia.arquivo, self.guide.arquivo)

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "test-key",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "test-secret",
            "REDGED_WASABI_BUCKET": "redentor",
            "REDGED_WASABI_REGION": "us-east-1",
            "REDGED_WASABI_KEY_PREFIX": "",
        },
        clear=False,
    )
    @patch("core.guide_registration.upload_file")
    def test_send_lote_uploads_to_wasabi(self, mock_upload):
        mock_upload.return_value = "42/guia-wasabi.pdf"
        result = send_lot_to_database(self.lote, self.user)
        self.assertEqual(result["enviadas"], 1)
        self.assertEqual(result["wasabi_enviados"], 1)
        mock_upload.assert_called_once()
        guia = Guia.objects.get(guia="9998887776")
        self.assertEqual(guia.arquivo, "42/guia-wasabi.pdf")
        self.guide.refresh_from_db()
        self.assertEqual(self.guide.arquivo, "42/guia-wasabi.pdf")

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "test-key",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "test-secret",
            "REDGED_WASABI_BUCKET": "redentor",
        },
        clear=False,
    )
    @patch("core.guide_registration.upload_file", side_effect=Exception("Wasabi: timeout"))
    def test_send_lote_wasabi_failure_does_not_create_guia(self, _mock_upload):
        result = send_lot_to_database(self.lote, self.user)
        self.assertEqual(result["enviadas"], 0)
        self.assertEqual(len(result["erros"]), 1)
        self.assertFalse(Guia.objects.filter(guia="9998887776").exists())
        self.guide.refresh_from_db()
        self.assertEqual(self.guide.status.name, "Registrada")
