import io
import json
import tempfile
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from core.integrations import legacy_swift, wasabi_storage
from core.integrations.legacy_swift import SwiftSettings
from core.integrations.wasabi_storage import WasabiSettings
from core.management.commands.redged_swift_to_wasabi import build_report
from core.models import Guia

SWIFT = SwiftSettings(
    auth_url="",
    user="",
    key="",
    storage_url="http://swift.local/v1/AUTH_x",
    container="redentor",
    timeout=10,
)
WASABI = WasabiSettings(
    enabled=True,
    access_key_id="a",
    secret_access_key="b",
    bucket="redged-files",
    region="us-east-1",
    endpoint_url="https://s3.us-east-1.wasabisys.com",
    key_prefix="redged/",
    acl="private",
    upload_timeout=120,
)


def _response(rows, status=200):
    response = MagicMock()
    response.status = status
    response.read.return_value = json.dumps(rows).encode("utf-8")
    response.__enter__.return_value = response
    return response


class SwiftListTests(SimpleTestCase):
    @patch.object(legacy_swift, "LIST_PAGE_SIZE", 2)
    @patch("core.integrations.legacy_swift.urllib.request.urlopen")
    def test_list_objects_follows_marker(self, urlopen):
        urlopen.side_effect = [
            _response([{"name": "a.pdf", "bytes": 1}, {"name": "b.pdf", "bytes": 2}]),
            _response([{"name": "c.pdf", "bytes": 3}]),
        ]
        names = [row["name"] for row in legacy_swift.list_objects(SWIFT)]
        self.assertEqual(names, ["a.pdf", "b.pdf", "c.pdf"])
        second_url = urlopen.call_args_list[1].args[0].full_url
        self.assertIn("marker=b.pdf", second_url)


class BuildReportTests(SimpleTestCase):
    def test_missing_and_referenced(self):
        report = build_report(
            {"a.pdf": 1, "b.pdf": 2, "c.pdf": 3},
            {"a.pdf"},
            {"b.pdf", "z.pdf"},
        )
        self.assertEqual(report["swift_total"], 3)
        self.assertEqual(report["already_in_wasabi"], 1)
        self.assertEqual(report["missing_in_wasabi"], ["b.pdf", "c.pdf"])
        self.assertEqual(report["missing_referenced"], ["b.pdf"])
        self.assertEqual(report["referenced_nowhere"], ["z.pdf"])


class UploadBytesTests(SimpleTestCase):
    @patch("core.integrations.wasabi_storage._s3_client")
    def test_refuses_to_overwrite(self, client_factory):
        client = client_factory.return_value
        client.head_object.return_value = {"ContentLength": 5}
        with self.assertRaises(wasabi_storage.WasabiObjectExists):
            wasabi_storage.upload_bytes(b"%PDF-", "redged/legado/a.pdf", settings=WASABI)
        client.put_object.assert_not_called()

    def test_rejects_key_outside_prefix(self):
        with self.assertRaises(wasabi_storage.WasabiKeyError):
            wasabi_storage.upload_bytes(b"%PDF-", "outro/a.pdf", settings=WASABI)


@override_settings(BASE_DIR=tempfile.mkdtemp())
class CommandTests(TestCase):
    def _run(self, *args, existing=("a.pdf",)):
        listed = [("redged/legado/%s" % name, 1) for name in existing]
        swift_rows = [{"name": "a.pdf", "bytes": 5}, {"name": "b.pdf", "bytes": 5}]
        out = io.StringIO()
        with patch.object(legacy_swift, "get_swift_settings", return_value=SWIFT), \
             patch.object(wasabi_storage, "get_wasabi_settings", return_value=WASABI), \
             patch.object(legacy_swift, "list_objects", return_value=iter(swift_rows)), \
             patch.object(wasabi_storage, "list_keys", return_value=iter(listed)), \
             patch.object(legacy_swift, "fetch_object", return_value=b"%PDF-") as fetch, \
             patch.object(wasabi_storage, "upload_bytes") as upload, \
             patch.object(wasabi_storage, "head_object_info", return_value={"exists": True, "content_length": 5}), \
             patch.object(wasabi_storage, "delete_object") as delete:
            call_command("redged_swift_to_wasabi", *args, stdout=out)
        return out.getvalue(), fetch, upload, delete

    def test_report_only_copies_nothing(self):
        output, fetch, upload, delete = self._run()
        self.assertIn("Faltando no Wasabi: 1", output)
        fetch.assert_not_called()
        upload.assert_not_called()
        delete.assert_not_called()

    def test_copy_only_missing_objects(self):
        Guia.objects.create(guia="123", arquivo="b.pdf")
        output, fetch, upload, delete = self._run("--copy")
        fetch.assert_called_once_with("b.pdf", SWIFT)
        upload.assert_called_once()
        self.assertEqual(upload.call_args.args[1], "redged/legado/b.pdf")
        delete.assert_not_called()
        self.assertIn("Copiados: 1 de 1", output)
