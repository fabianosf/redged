import io
import os
import urllib.error
from unittest.mock import MagicMock, patch

import pypdfium2 as pdfium
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from .integrations import legacy_swift, wasabi_storage
from .models import Guia

SWIFT_ENV = {
    "REDGED_SWIFT_ENABLED": "1",
    "REDGED_SWIFT_AUTH_URL": "http://swift.test/auth/v1.0/",
    "REDGED_SWIFT_USER": "u",
    "REDGED_SWIFT_KEY": "k",
    "REDGED_SWIFT_CONTAINER": "redentor",
}


def make_pdf(pages=1) -> bytes:
    document = pdfium.PdfDocument.new()
    for _ in range(pages):
        document.new_page(200, 200)
    buffer = io.BytesIO()
    document.save(buffer)
    document.close()
    return buffer.getvalue()


def fake_response(body=b"", headers=None):
    response = MagicMock()
    response.read.return_value = body
    response.headers = headers or {}
    response.__enter__.return_value = response
    return response


class LegacySwiftClientTests(SimpleTestCase):
    def setUp(self):
        legacy_swift._token_cache.clear()

    def test_legacy_names_exclude_wasabi_keys_and_traversal(self):
        self.assertTrue(legacy_swift.is_legacy_object_name("guia-195-sVVM6.pdf"))
        self.assertFalse(legacy_swift.is_legacy_object_name("redged/13/guia.pdf"))
        self.assertFalse(legacy_swift.is_legacy_object_name("../etc/passwd"))
        self.assertFalse(legacy_swift.is_legacy_object_name(""))

    @patch.dict(os.environ, {"REDGED_SWIFT_ENABLED": "0"})
    def test_disabled_by_default(self):
        self.assertIsNone(legacy_swift.get_swift_settings())
        with self.assertRaises(legacy_swift.SwiftUnavailable):
            legacy_swift.fetch_object("guia-1.pdf")

    @patch.dict(os.environ, SWIFT_ENV)
    @patch("core.integrations.legacy_swift.urllib.request.urlopen")
    def test_fetch_logs_in_and_reuses_token(self, urlopen):
        auth = fake_response(headers={"X-Storage-Url": "http://swift.test/v1/AUTH_admin", "X-Auth-Token": "tok"})
        urlopen.side_effect = [auth, fake_response(b"%PDF-1"), fake_response(b"%PDF-2")]

        self.assertEqual(legacy_swift.fetch_object("guia-1.pdf"), b"%PDF-1")
        self.assertEqual(legacy_swift.fetch_object("guia-2.pdf"), b"%PDF-2")

        self.assertEqual(urlopen.call_count, 3)
        request = urlopen.call_args_list[1].args[0]
        self.assertEqual(request.full_url, "http://swift.test/v1/AUTH_admin/redentor/guia-1.pdf")
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.headers["X-auth-token"], "tok")

    @patch.dict(os.environ, SWIFT_ENV)
    @patch("core.integrations.legacy_swift.urllib.request.urlopen")
    def test_expired_token_is_renewed_once(self, urlopen):
        expired = urllib.error.HTTPError("u", 401, "x", {}, None)
        auth = fake_response(headers={"X-Storage-Url": "http://s/v1/A", "X-Auth-Token": "t"})
        urlopen.side_effect = [auth, expired, auth, fake_response(b"%PDF-ok")]

        self.assertEqual(legacy_swift.fetch_object("guia-1.pdf"), b"%PDF-ok")

    @patch.dict(os.environ, SWIFT_ENV)
    @patch("core.integrations.legacy_swift.urllib.request.urlopen")
    def test_missing_object_raises_not_found(self, urlopen):
        auth = fake_response(headers={"X-Storage-Url": "http://s/v1/A", "X-Auth-Token": "t"})
        urlopen.side_effect = [auth, urllib.error.HTTPError("u", 404, "x", {}, None)]

        with self.assertRaises(legacy_swift.SwiftObjectNotFound):
            legacy_swift.fetch_object("guia-1.pdf")


class GuideFileApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(username="consulta", password="x")
        group, _ = Group.objects.get_or_create(name="Somente Consulta")
        group.user_set.add(self.user)
        self.client.force_authenticate(self.user)

    @patch("core.guide_files.wasabi_storage.is_wasabi_configured", return_value=False)
    @patch("core.guide_files.legacy_swift.fetch_object", return_value=make_pdf())
    def test_view_legacy_guide_reads_from_swift(self, fetch, _wasabi):
        guide = Guia.objects.create(guia="4726731502", arquivo="guia-195-sVVM6.pdf")

        response = self.client.get("/api/guias/%s/pdf/" % guide.id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["X-RedGED-Origem"], "swift")
        self.assertIn("guia-4726731502.pdf", response["Content-Disposition"])
        fetch.assert_called_once_with("guia-195-sVVM6.pdf")

    def test_view_guide_without_file_returns_404(self):
        guide = Guia.objects.create(guia="1", arquivo="")

        response = self.client.get("/api/guias/%s/pdf/" % guide.id)

        self.assertEqual(response.status_code, 404)

    @patch("core.guide_files.wasabi_storage.is_wasabi_configured", return_value=False)
    @patch.dict(os.environ, {"REDGED_SWIFT_ENABLED": "0"})
    def test_view_legacy_guide_with_swift_disabled_explains(self, _wasabi):
        guide = Guia.objects.create(guia="1", arquivo="guia-1-abc.pdf")

        response = self.client.get("/api/guias/%s/pdf/" % guide.id)

        self.assertEqual(response.status_code, 503)
        self.assertIn("Swift", response.json()["detail"])

    @patch("core.guide_files.wasabi_storage.download_object", return_value=make_pdf())
    def test_view_new_guide_reads_from_wasabi(self, download):
        guide = Guia.objects.create(guia="2", arquivo="redged/13/guia.pdf")

        response = self.client.get("/api/guias/%s/pdf/" % guide.id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-RedGED-Origem"], "wasabi")
        download.assert_called_once_with("redged/13/guia.pdf")

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "k",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "s",
            "REDGED_WASABI_BUCKET": "redged-files",
            "REDGED_WASABI_KEY_PREFIX": "redged",
            "REDGED_WASABI_LEGACY_PREFIX": "legado",
        },
    )
    @patch("core.guide_files.wasabi_storage.download_object", return_value=make_pdf())
    @patch("core.guide_files.legacy_swift.fetch_object")
    def test_view_legacy_guide_reads_from_wasabi_legado(self, fetch, download):
        guide = Guia.objects.create(guia="4726724083", arquivo="guia-19-K1TDH.pdf")

        response = self.client.get("/api/guias/%s/pdf/" % guide.id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-RedGED-Origem"], "wasabi")
        download.assert_called_once_with("redged/legado/guia-19-K1TDH.pdf")
        fetch.assert_not_called()

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "k",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "s",
            "REDGED_WASABI_BUCKET": "redged-files",
            "REDGED_WASABI_KEY_PREFIX": "redged",
            "REDGED_WASABI_LEGACY_PREFIX": "legado",
        },
    )
    @patch(
        "core.guide_files.wasabi_storage.download_object",
        side_effect=wasabi_storage.WasabiObjectNotFound("ausente"),
    )
    @patch("core.guide_files.legacy_swift.fetch_object", return_value=make_pdf())
    def test_view_legacy_guide_falls_back_to_swift_when_missing_on_wasabi(self, fetch, download):
        guide = Guia.objects.create(guia="4726724083", arquivo="guia-19-K1TDH.pdf")

        response = self.client.get("/api/guias/%s/pdf/" % guide.id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-RedGED-Origem"], "swift")
        download.assert_called_once_with("redged/legado/guia-19-K1TDH.pdf")
        fetch.assert_called_once_with("guia-19-K1TDH.pdf")

    @patch.dict(
        os.environ,
        {
            "REDGED_WASABI_ENABLED": "1",
            "REDGED_WASABI_ACCESS_KEY_ID": "k",
            "REDGED_WASABI_SECRET_ACCESS_KEY": "s",
            "REDGED_WASABI_BUCKET": "redged-files",
            "REDGED_WASABI_KEY_PREFIX": "redged",
            "REDGED_WASABI_LEGACY_PREFIX": "legado",
        },
    )
    @patch(
        "core.guide_files.wasabi_storage.download_object",
        side_effect=wasabi_storage.WasabiObjectNotFound("ausente"),
    )
    @patch(
        "core.guide_files.legacy_swift.fetch_object",
        side_effect=legacy_swift.SwiftObjectNotFound("Arquivo x nao existe no Swift."),
    )
    def test_view_legacy_missing_shows_wasabi_message_not_swift(self, fetch, download):
        guide = Guia.objects.create(guia="4726724084", arquivo="guia-0-j93lw.pdf")

        response = self.client.get("/api/guias/%s/pdf/" % guide.id)

        self.assertEqual(response.status_code, 404)
        detail = response.json().get("detail", "")
        self.assertIn("Wasabi", detail)
        self.assertIn("guia-0-j93lw.pdf", detail)
        self.assertNotIn("Swift", detail)
        download.assert_called_once_with("redged/legado/guia-0-j93lw.pdf")
        fetch.assert_called_once_with("guia-0-j93lw.pdf")

    @patch("core.guide_files.wasabi_storage.is_wasabi_configured", return_value=False)
    @patch("core.guide_files.legacy_swift.fetch_object")
    def test_merge_joins_pdfs_in_order_and_skips_missing(self, fetch, _wasabi):
        pdfs = {"a.pdf": make_pdf(1), "b.pdf": make_pdf(2)}

        def fake_fetch(name):
            if name not in pdfs:
                raise legacy_swift.SwiftObjectNotFound("nao existe")
            return pdfs[name]

        fetch.side_effect = fake_fetch
        first = Guia.objects.create(guia="10", arquivo="a.pdf")
        missing = Guia.objects.create(guia="11", arquivo="sumiu.pdf")
        second = Guia.objects.create(guia="12", arquivo="b.pdf")

        response = self.client.get(
            "/api/guias/juntar-pdf/?ids=%s,%s,%s" % (second.id, missing.id, first.id)
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-RedGED-Ignoradas"], "1")
        merged = pdfium.PdfDocument(response.content)
        self.assertEqual(len(merged), 3)
        merged.close()

    def test_merge_validates_ids(self):
        self.assertEqual(self.client.get("/api/guias/juntar-pdf/?ids=").status_code, 400)
        self.assertEqual(self.client.get("/api/guias/juntar-pdf/?ids=1,x").status_code, 400)
        many = ",".join(str(n) for n in range(1, 102))
        self.assertEqual(self.client.get("/api/guias/juntar-pdf/?ids=%s" % many).status_code, 400)

    @patch("core.guide_files.wasabi_storage.is_wasabi_configured", return_value=False)
    @patch("core.guide_files.legacy_swift.fetch_object", side_effect=legacy_swift.SwiftObjectNotFound("x"))
    def test_merge_without_any_pdf_returns_404(self, fetch, _wasabi):
        guide = Guia.objects.create(guia="10", arquivo="a.pdf")

        response = self.client.get("/api/guias/juntar-pdf/?ids=%s" % guide.id)

        self.assertEqual(response.status_code, 404)

    def test_user_without_access_cannot_read_pdf(self):
        outsider = get_user_model().objects.create_user(username="fora", password="x")
        client = APIClient()
        client.force_authenticate(outsider)
        guide = Guia.objects.create(guia="1", arquivo="guia-1.pdf")

        response = client.get("/api/guias/%s/pdf/" % guide.id)

        self.assertIn(response.status_code, (403, 404))
