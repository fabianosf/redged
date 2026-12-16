"""Testes dos scanners universais: eSCL nativo, SANE (ADF), composite, endpoints e agente local."""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pypdfium2 as pdfium
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import SimpleTestCase, TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from core.models import Lote, ScanDocument
from core.scanner_backends import escl_native, sane
from core.scanner_backends.base import ScannerDevice
from core.scanner_backends.composite import (
    CompositeScannerBackend,
    canonical_device_id,
    is_duplicate,
)
from core.scanner_backends.escl_native import EsclError, EsclNativeScannerBackend
from core.scanner_backends.registry import (
    ScannerDiscoveryResult,
    get_active_scanner_backend,
)

AGENT_DIR = Path(__file__).resolve().parents[2] / "agent"


def _image_bytes(fmt: str, color: str = "white") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (120, 160), color).save(buffer, format=fmt)
    return buffer.getvalue()


def _pdf_page_count(data: bytes) -> int:
    document = pdfium.PdfDocument(data)
    try:
        return len(document)
    finally:
        document.close()


# --------------------------------------------------------------------------- #
# SANE
# --------------------------------------------------------------------------- #

SCANIMAGE_L = """\
device `genesys:libusb:001:004' is a Canon LiDE 220 flatbed scanner
device `airscan:e0:HP Color LaserJet MFP M479' is a eSCL HP Color LaserJet MFP M479 ip=10.0.0.5
device `net:scan-server:epkowa:interpreter:001:002' is a Epson DS-860 sheetfed scanner
device `hpaio:/net/Officejet_Pro?ip=10.0.0.9' is a Hewlett-Packard Officejet_Pro multi-function peripheral
"""

SCANIMAGE_HELP = """\
Usage: scanimage [OPTION]...

Options specific to device `airscan:e0:HP':
  Scan mode:
    --resolution 75|100|150|200|300|600dpi [75]
    --source Flatbed|ADF|ADF Duplex [Flatbed]
"""

SCANIMAGE_HELP_FLATBED_ONLY = """\
Options specific to device `genesys:libusb:001:004':
    --resolution 75..1200dpi (in steps of 1) [200]
    --source Flatbed [Flatbed]
"""


class SaneParserTests(SimpleTestCase):
    def test_parse_list_handles_usb_airscan_net_and_mfp(self):
        devices = sane._parse_scanner_output(SCANIMAGE_L)
        by_name = {item.device: item for item in devices}
        self.assertEqual(len(devices), 4)
        self.assertEqual(by_name["genesys:libusb:001:004"].source, "local")
        self.assertEqual(by_name["airscan:e0:HP Color LaserJet MFP M479"].source, "network")
        self.assertEqual(
            by_name["net:scan-server:epkowa:interpreter:001:002"].source, "network"
        )
        self.assertEqual(
            by_name["hpaio:/net/Officejet_Pro?ip=10.0.0.9"].source, "network"
        )

    def test_parse_help_capabilities_and_source_mapping(self):
        caps = sane.parse_help_capabilities(SCANIMAGE_HELP)
        self.assertTrue(caps["adf"])
        self.assertTrue(caps["duplex"])
        self.assertTrue(caps["platen"])
        self.assertIn(300, caps["resolutions"])
        self.assertEqual(sane.map_source_option(caps["sources"], "feeder"), "ADF")
        self.assertEqual(sane.map_source_option(caps["sources"], "duplex"), "ADF Duplex")
        self.assertEqual(sane.map_source_option(caps["sources"], "glass"), "Flatbed")

    def test_parse_help_range_resolution(self):
        caps = sane.parse_help_capabilities(SCANIMAGE_HELP_FLATBED_ONLY)
        self.assertFalse(caps["adf"])
        self.assertEqual(caps["resolutions"][0], 75)
        self.assertIn(1200, caps["resolutions"])


class SaneBatchTests(SimpleTestCase):
    def setUp(self):
        patcher = patch.object(sane, "get_scanimage_bin", return_value="scanimage")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _fake_run(self, help_text, pages=3, exit_code=7):
        calls = []

        def fake(args, *, timeout):
            calls.append(args)
            if "--help" in args:
                return MagicMock(returncode=0, stdout=help_text, stderr="")
            batch = next(a for a in args if a.startswith("--batch="))
            pattern = batch.split("=", 1)[1]
            for number in range(1, pages + 1):
                Path(pattern % number).write_bytes(_image_bytes("TIFF"))
            # scanimage termina com 7 (NO_DOCS) quando o ADF esvazia
            return MagicMock(returncode=exit_code, stdout="", stderr="no more documents")

        return fake, calls

    def test_adf_batch_creates_one_pdf_per_sheet(self):
        fake, calls = self._fake_run(SCANIMAGE_HELP, pages=3)
        with tempfile.TemporaryDirectory() as out, patch.object(sane, "_run", side_effect=fake):
            paths = sane.SaneScannerBackend().scan_batch_split_pdf(
                "sane:airscan:e0:HP", out, source="feeder", dpi=300
            )
            self.assertEqual(len(paths), 3)
            for path in paths:
                self.assertEqual(_pdf_page_count(Path(path).read_bytes()), 1)
        batch_args = calls[-1]
        self.assertIn("--device-name=airscan:e0:HP", batch_args)
        self.assertIn("--source=ADF", batch_args)
        self.assertIn("--resolution=300", batch_args)

    def test_duplex_uses_adf_duplex_source(self):
        fake, calls = self._fake_run(SCANIMAGE_HELP, pages=2)
        with tempfile.TemporaryDirectory() as out, patch.object(sane, "_run", side_effect=fake):
            sane.SaneScannerBackend().scan_batch_split_pdf("x", out, source="duplex")
        self.assertIn("--source=ADF Duplex", calls[-1])

    def test_scanner_without_adf_gives_clear_error(self):
        fake, _calls = self._fake_run(SCANIMAGE_HELP_FLATBED_ONLY)
        with tempfile.TemporaryDirectory() as out, patch.object(sane, "_run", side_effect=fake):
            with self.assertRaisesRegex(RuntimeError, "ADF"):
                sane.SaneScannerBackend().scan_batch_split_pdf("x", out, source="feeder")

    def test_empty_feeder_without_pages_raises(self):
        fake, _calls = self._fake_run(SCANIMAGE_HELP, pages=0)
        with tempfile.TemporaryDirectory() as out, patch.object(sane, "_run", side_effect=fake):
            with self.assertRaises(RuntimeError):
                sane.SaneScannerBackend().scan_batch_split_pdf("x", out, source="feeder")

    def test_invalid_device_and_dpi_rejected(self):
        backend = sane.SaneScannerBackend()
        with tempfile.TemporaryDirectory() as out:
            with self.assertRaises(ValueError):
                backend.scan_batch_split_pdf("--evil", out)
            with self.assertRaises(ValueError):
                backend.scan_batch_split_pdf("dev", out, dpi=5)

    def test_list_devices_uses_dash_L_and_attaches_capabilities(self):
        def fake(args, *, timeout):
            if "-L" in args:
                return MagicMock(returncode=0, stdout=SCANIMAGE_L, stderr="")
            return MagicMock(returncode=0, stdout=SCANIMAGE_HELP, stderr="")

        sane._caps_cache.clear()
        with patch.object(sane, "_run", side_effect=fake):
            devices = sane.SaneScannerBackend().list_devices()
        self.assertEqual(len(devices), 4)
        self.assertTrue(all(item.capabilities and item.capabilities["adf"] for item in devices))


# --------------------------------------------------------------------------- #
# eSCL (servidor HTTP falso)
# --------------------------------------------------------------------------- #

CAPABILITIES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<scan:ScannerCapabilities xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm"
    xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03">
  <pwg:Version>2.6</pwg:Version>
  <pwg:MakeAndModel>Fake MFP 9000</pwg:MakeAndModel>
  <scan:UUID>1234</scan:UUID>
  <scan:Platen><scan:PlatenInputCaps>
    <scan:MaxWidth>2550</scan:MaxWidth><scan:MaxHeight>3507</scan:MaxHeight>
    <scan:SettingProfiles><scan:SettingProfile>
      <scan:ColorModes><scan:ColorMode>RGB24</scan:ColorMode></scan:ColorModes>
      <scan:DocumentFormats><pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat>
        <pwg:DocumentFormat>application/pdf</pwg:DocumentFormat></scan:DocumentFormats>
      <scan:SupportedResolutions><scan:DiscreteResolutions>
        <scan:DiscreteResolution><scan:XResolution>200</scan:XResolution><scan:YResolution>200</scan:YResolution></scan:DiscreteResolution>
        <scan:DiscreteResolution><scan:XResolution>300</scan:XResolution><scan:YResolution>300</scan:YResolution></scan:DiscreteResolution>
      </scan:DiscreteResolutions></scan:SupportedResolutions>
    </scan:SettingProfile></scan:SettingProfiles>
  </scan:PlatenInputCaps></scan:Platen>
  %(adf)s
</scan:ScannerCapabilities>
"""

ADF_XML = """<scan:Adf>
  <scan:AdfSimplexInputCaps><scan:MaxWidth>2550</scan:MaxWidth><scan:MaxHeight>4200</scan:MaxHeight></scan:AdfSimplexInputCaps>
  <scan:AdfDuplexInputCaps><scan:MaxWidth>2550</scan:MaxWidth><scan:MaxHeight>4200</scan:MaxHeight></scan:AdfDuplexInputCaps>
</scan:Adf>"""


class FakeEsclServer:
    """Scanner eSCL minimo: ADF com N folhas ou um unico PDF multipagina."""

    def __init__(self, *, sheets=3, with_adf=True, pdf_response=False):
        self.sheets = sheets
        self.with_adf = with_adf
        self.pdf_response = pdf_response
        self.posted: list[str] = []
        self.served = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return None

            def _send(self, status, body=b"", headers=None):
                self.send_response(status)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.endswith("/ScannerCapabilities"):
                    xml = CAPABILITIES_XML % {"adf": ADF_XML if outer.with_adf else ""}
                    self._send(200, xml.encode(), {"Content-Type": "text/xml"})
                elif self.path.endswith("/NextDocument"):
                    if outer.served >= (1 if outer.pdf_response else outer.sheets):
                        self._send(404)
                        return
                    outer.served += 1
                    if outer.pdf_response:
                        buffer = io.BytesIO()
                        pages = [Image.new("RGB", (100, 100), c) for c in ("red", "blue")]
                        pages[0].save(buffer, "PDF", save_all=True, append_images=pages[1:])
                        self._send(200, buffer.getvalue(), {"Content-Type": "application/pdf"})
                    else:
                        self._send(200, _image_bytes("JPEG"), {"Content-Type": "image/jpeg"})
                else:
                    self._send(404)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                outer.posted.append(self.rfile.read(length).decode())
                outer.served = 0
                self._send(201, b"", {"Location": "/eSCL/ScanJobs/42"})

            def do_DELETE(self):
                self._send(200)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self):
        return "http://127.0.0.1:%s/eSCL/" % self.httpd.server_address[1]

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.httpd.shutdown()
        self.httpd.server_close()


class EsclNativeTests(SimpleTestCase):
    def test_capabilities_are_parsed(self):
        with FakeEsclServer() as server:
            caps = escl_native.fetch_capabilities(server.url)
        self.assertEqual(caps.make_and_model, "Fake MFP 9000")
        self.assertTrue(caps.platen and caps.feeder and caps.duplex)
        self.assertEqual(caps.resolutions, [200, 300])
        self.assertIn("image/jpeg", caps.formats)

    def test_adf_loop_downloads_until_404_one_pdf_per_sheet(self):
        with FakeEsclServer(sheets=4) as server:
            pages = escl_native.scan_pages_as_pdfs(server.url, source="feeder", dpi=300)
            settings = server.posted[0]
        self.assertEqual(len(pages), 4)
        self.assertTrue(all(_pdf_page_count(page) == 1 for page in pages))
        self.assertIn("<pwg:InputSource>Feeder</pwg:InputSource>", settings)
        self.assertIn("<scan:XResolution>300</scan:XResolution>", settings)
        self.assertNotIn("<scan:Duplex>", settings)

    def test_duplex_and_glass_settings(self):
        with FakeEsclServer(sheets=1) as server:
            escl_native.scan_pages_as_pdfs(server.url, source="duplex")
            escl_native.scan_pages_as_pdfs(server.url, source="glass")
            duplex_settings, glass_settings = server.posted
        self.assertIn("<scan:Duplex>true</scan:Duplex>", duplex_settings)
        self.assertIn("<pwg:InputSource>Platen</pwg:InputSource>", glass_settings)

    def test_pdf_response_is_split_per_page(self):
        with FakeEsclServer(pdf_response=True) as server:
            pages = escl_native.scan_pages_as_pdfs(server.url, source="feeder")
        self.assertEqual(len(pages), 2)
        self.assertTrue(all(_pdf_page_count(page) == 1 for page in pages))

    def test_feeder_requested_but_not_available(self):
        with FakeEsclServer(with_adf=False) as server:
            with self.assertRaisesRegex(EsclError, "ADF"):
                escl_native.scan_pages_as_pdfs(server.url, source="feeder")

    def test_backend_batch_writes_numbered_pdfs_and_routes_prefixed_id(self):
        backend = EsclNativeScannerBackend()
        with FakeEsclServer(sheets=2) as server, tempfile.TemporaryDirectory() as out:
            paths = backend.scan_batch_split_pdf("escl:" + server.url, out, source="feeder")
            single = Path(out) / "single.pdf"
            backend.scan_to_pdf("escl:" + server.url, str(single))
            self.assertEqual(len(paths), 2)
            self.assertTrue(paths[0].endswith("guia-001.pdf"))
            self.assertEqual(_pdf_page_count(single.read_bytes()), 2)  # mesa: paginas unidas

    def test_list_devices_probes_registered_hosts(self):
        with FakeEsclServer() as server:
            host = server.url.split("//")[1].split("/")[0]
            with patch.object(escl_native, "get_escl_network_hosts", return_value=[host]), patch.object(
                escl_native, "get_escl_manual_urls", return_value=[]
            ), patch.object(escl_native, "escl_mdns_enabled", return_value=False):
                devices, discovery = EsclNativeScannerBackend().list_devices()
        self.assertEqual(len(devices), 1)
        device = devices[0]
        self.assertEqual(device.device, "escl:" + server.url)
        self.assertEqual(device.source, "network")
        self.assertIn("Fake MFP 9000", device.description)
        self.assertTrue(device.capabilities["adf"])
        steps = {entry["step"]: entry for entry in discovery}
        self.assertEqual(steps["escl_probe_hosts"]["count"], 1)
        self.assertEqual(steps["escl_mdns"]["status"], "skipped")

    def test_mdns_missing_library_is_reported_not_raised(self):
        with patch.object(escl_native, "get_escl_network_hosts", return_value=[]), patch.object(
            escl_native, "get_escl_manual_urls", return_value=[]
        ), patch.object(
            escl_native, "mdns_discover_urls", side_effect=EsclError("zeroconf ausente")
        ):
            devices, discovery = EsclNativeScannerBackend().list_devices(force_mdns=True)
        self.assertEqual(devices, [])
        mdns = next(entry for entry in discovery if entry["step"] == "escl_mdns")
        self.assertEqual(mdns["status"], "error")


# --------------------------------------------------------------------------- #
# Composite / registry
# --------------------------------------------------------------------------- #


def _dev(device, description, backend, source="network", model="", driver=""):
    return ScannerDevice(
        device=device,
        description=description,
        backend=backend,
        driver=driver,
        source=source,
        model=model,
    )


class CompositeTests(SimpleTestCase):
    def test_dedup_prefers_escl_over_airscan_for_same_mfp(self):
        escl_dev = _dev(
            "escl:http://10.0.0.5/eSCL/",
            "HP Color LaserJet MFP M479 (REDE/eSCL)",
            "escl",
            model="HP Color LaserJet MFP M479",
        )
        sane_dev = _dev(
            "sane:airscan:e0:HP Color LaserJet MFP M479",
            "eSCL HP Color LaserJet MFP M479 ip=10.0.0.5",
            "sane",
            model="eSCL HP Color LaserJet MFP M479 ip=10.0.0.5",
        )
        self.assertTrue(is_duplicate(sane_dev, [escl_dev]))

    def test_two_units_of_same_model_on_different_hosts_are_kept(self):
        first = _dev("escl:http://10.0.0.5/eSCL/", "HP M479 (REDE/eSCL)", "escl", model="HP M479 MFP")
        second = _dev("escl:http://10.0.0.6/eSCL/", "HP M479 (REDE/eSCL)", "escl", model="HP M479 MFP")
        self.assertFalse(is_duplicate(second, [first]))

    def test_usb_devices_are_never_merged_by_model(self):
        usb = _dev("sane:genesys:1", "Canon LiDE 220", "sane", source="local", model="Canon LiDE 220")
        other = _dev("twain|Canon LiDE 220", "Canon LiDE 220 (TWAIN)", "naps2", source="local", model="Canon LiDE 220")
        self.assertFalse(is_duplicate(other, [usb]))

    def _composite(self):
        escl_backend = MagicMock()
        escl_backend.list_devices.return_value = (
            [_dev("escl:http://10.0.0.5/eSCL/", "Fake MFP (REDE/eSCL)", "escl", model="Fake MFP 9000")],
            [{"step": "escl_probe_hosts", "count": 1, "status": "ok", "duration_ms": 1}],
        )
        sane_backend = MagicMock()
        sane_backend.list_devices.return_value = [
            _dev("genesys:libusb:1:2", "Canon LiDE", "sane", source="local", driver="sane")
        ]
        naps2_backend = MagicMock()
        naps2_backend.list_devices.return_value = (
            [_dev("twain|EPSON ES-400", "EPSON ES-400 (TWAIN)", "naps2", source="local", driver="twain")],
            [{"step": "twain", "count": 1, "status": "ok", "duration_ms": 1}],
        )
        members = {"escl": escl_backend, "sane": sane_backend, "naps2": naps2_backend}
        return CompositeScannerBackend(members), members

    def test_lists_all_members_with_prefixed_ids(self):
        composite, _members = self._composite()
        devices, discovery = composite.list_devices(deep_network=True)
        ids = {item.device for item in devices}
        self.assertEqual(
            ids,
            {"escl:http://10.0.0.5/eSCL/", "sane:genesys:libusb:1:2", "twain|EPSON ES-400"},
        )
        self.assertTrue(any(entry["step"] == "sane" for entry in discovery))

    def test_member_failure_does_not_hide_other_devices(self):
        composite, members = self._composite()
        members["sane"].list_devices.side_effect = RuntimeError("scanimage ausente")
        devices, discovery = composite.list_devices()
        self.assertEqual(len(devices), 2)
        sane_entry = next(entry for entry in discovery if entry["step"] == "sane")
        self.assertEqual(sane_entry["status"], "error")

    def test_all_members_failing_raises(self):
        composite, members = self._composite()
        for backend in members.values():
            backend.list_devices.side_effect = RuntimeError("falhou")
        with self.assertRaises(RuntimeError):
            composite.list_devices()

    def test_routing_by_prefix_and_legacy_ids(self):
        composite, members = self._composite()
        self.assertEqual(composite.resolve("escl:http://x/eSCL/")[0], "escl")
        self.assertEqual(composite.resolve("http://x/eSCL/")[0], "escl")
        key, backend, inner = composite.resolve("sane:genesys:1")
        self.assertEqual((key, inner), ("sane", "genesys:1"))
        self.assertEqual(composite.resolve("twain|Scanner")[0], "naps2")
        self.assertEqual(composite.resolve("naps2:wia|Scanner")[2], "wia|Scanner")
        self.assertEqual(composite.resolve("genesys:libusb:1:2")[0], "sane")

    def test_batch_scan_is_routed_to_the_right_backend(self):
        composite, members = self._composite()
        members["sane"].scan_batch_split_pdf.return_value = ["a.pdf"]
        members["escl"].scan_batch_split_pdf.return_value = ["b.pdf"]
        self.assertEqual(
            composite.scan_batch_split_pdf("sane:dev", "out", source="feeder", dpi=300), ["a.pdf"]
        )
        members["sane"].scan_batch_split_pdf.assert_called_once_with(
            "dev", "out", source="feeder", dpi=300
        )
        self.assertEqual(composite.scan_batch_split_pdf("escl:http://h/eSCL/", "out"), ["b.pdf"])

    def test_backend_without_batch_support_gives_clear_error(self):
        class NoBatch:
            name = "x"

        composite = CompositeScannerBackend({"sane": NoBatch()})
        with self.assertRaisesRegex(RuntimeError, "lote"):
            composite.scan_batch_split_pdf("sane:dev", "out")

    def test_canonical_device_id_accepts_legacy_values(self):
        known = ["sane:genesys:1", "escl:http://h/eSCL/", "twain|X"]
        self.assertEqual(canonical_device_id("genesys:1", known), "sane:genesys:1")
        self.assertEqual(canonical_device_id("http://h/eSCL/", known), "escl:http://h/eSCL/")
        self.assertEqual(canonical_device_id("twain|X", known), "twain|X")
        self.assertIsNone(canonical_device_id("nope", known))


class RegistryAutoTests(SimpleTestCase):
    def test_auto_returns_composite_with_detected_members(self):
        with patch(
            "core.scanner_backends.registry._configured_backend_name", return_value="auto"
        ), patch(
            "core.scanner_backends.registry._naps2_console_override", return_value=""
        ), patch(
            "core.scanner_backends.registry.resolve_naps2_console", return_value=None
        ), patch(
            "core.scanner_backends.naps2.resolve_naps2_console", return_value=None
        ), patch(
            "core.scanner_backends.registry._sane_available", return_value=True
        ), patch.dict(os.environ, {"REDGED_SCANNER_BACKENDS": ""}):
            backend = get_active_scanner_backend()
        self.assertEqual(backend.name, "composite")
        self.assertEqual(backend.member_names, ["escl", "sane"])

    def test_explicit_members_and_forced_modes(self):
        base = {
            "core.scanner_backends.registry._naps2_console_override": "",
        }
        with patch("core.scanner_backends.registry._naps2_console_override", return_value=""), patch(
            "core.scanner_backends.registry.resolve_naps2_console", return_value=None
        ), patch("core.scanner_backends.naps2.resolve_naps2_console", return_value=None):
            with patch(
                "core.scanner_backends.registry._configured_backend_name", return_value="auto"
            ), patch.dict(os.environ, {"REDGED_SCANNER_BACKENDS": "sane"}):
                self.assertEqual(get_active_scanner_backend().member_names, ["sane"])
            for mode, expected in (("sane", "sane"), ("escl", "escl")):
                with patch(
                    "core.scanner_backends.registry._configured_backend_name", return_value=mode
                ):
                    self.assertEqual(get_active_scanner_backend().name, expected)
        self.assertTrue(base)


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #


class ScannerEndpointTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            username="scan-universal", password="test-password"
        )
        Group.objects.create(name="Digitalizadores").user_set.add(self.user)
        self.client.force_authenticate(self.user)
        self.lote = Lote.objects.create(
            tipo_de_lote=Lote.Tipo.GUIA_1, nome_do_lote="Lote universal"
        )
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        override = override_settings(MEDIA_ROOT=Path(tempdir.name))
        override.enable()
        self.addCleanup(override.disable)

    def _result(self, devices):
        return ScannerDiscoveryResult(
            devices=devices, discovery=[], warnings=[], discovery_summary="ok"
        )

    def test_devices_endpoint_exposes_location_capabilities_and_agent(self):
        devices = [
            {
                "device": "escl:http://10.0.0.5/eSCL/",
                "description": "Fake MFP (REDE/eSCL)",
                "backend": "escl",
                "source": "network",
                "location": "network",
                "capabilities": {"adf": True, "duplex": True, "resolutions": [200, 300]},
            },
            {
                "device": "sane:genesys:1",
                "description": "Canon",
                "backend": "sane",
                "source": "local",
                "location": "server_usb",
            },
        ]
        with patch("core.views.list_scanners", return_value=self._result(devices)), patch(
            "core.views.scanner_capabilities",
            return_value={"backend": "composite", "members": ["escl", "sane"]},
        ), patch.dict(os.environ, {"REDGED_AGENT_URL": "http://127.0.0.1:9999"}):
            response = self.client.get("/api/digitalizacao/scanners/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["backend"], "composite")
        self.assertEqual(payload["device_count"], 1)
        self.assertEqual(payload["network_device_count"], 0)
        self.assertEqual(payload["devices"][0]["device"], "sane:genesys:1")
        self.assertEqual(payload["devices"][0]["location"], "server_usb")
        self.assertTrue(payload["local_only"])
        self.assertEqual(payload["agent"]["url"], "http://127.0.0.1:9999")
        self.assertTrue(payload["agent"]["enabled"])

    def test_batch_scan_accepts_legacy_id_and_routes_canonical_id(self):
        devices = [
            {
                "device": "sane:airscan:e0:HP",
                "description": "HP",
                "backend": "sane",
                "source": "network",
            }
        ]

        def fake_batch(device, output_dir, **kwargs):
            self.assertEqual(device, "sane:airscan:e0:HP")
            self.assertEqual(kwargs["source"], "duplex")
            self.assertEqual(kwargs["dpi"], 300)
            paths = []
            for index in (1, 2):
                path = Path(output_dir) / ("guia-%03d.pdf" % index)
                path.write_bytes(b"%PDF-1.4\nteste")
                paths.append(str(path))
            return paths

        with patch("core.views.list_scanners", return_value=self._result(devices)), patch(
            "core.views.scan_batch_split_pdf", side_effect=fake_batch
        ):
            response = self.client.post(
                "/api/lotes/%s/digitalizar-lote/" % self.lote.id,
                {"device": "airscan:e0:HP", "source": "duplex", "dpi": 300},
                format="json",
            )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["pages_scanned"], 2)
        self.assertEqual(ScanDocument.objects.filter(lote=self.lote).count(), 2)

    def test_unknown_device_is_rejected(self):
        with patch("core.views.list_scanners", return_value=self._result([])):
            response = self.client.post(
                "/api/lotes/%s/digitalizar-lote/" % self.lote.id,
                {"device": "sane:nao-existe"},
                format="json",
            )
        self.assertEqual(response.status_code, 400)


# --------------------------------------------------------------------------- #
# Agente local
# --------------------------------------------------------------------------- #


def _load_agent_module():
    if str(AGENT_DIR) not in sys.path:
        sys.path.insert(0, str(AGENT_DIR))
    import redged_scan_agent

    return redged_scan_agent


class AgentTests(SimpleTestCase):
    ORIGIN = "http://localhost:5173"
    TOKEN = "segredo-de-teste"

    def setUp(self):
        agent = _load_agent_module()

        def fake_batch(device, directory, source="feeder", dpi=200):
            paths = []
            for index in (1, 2):
                path = Path(directory) / ("guia-%03d.pdf" % index)
                path.write_bytes(b"%PDF-1.4\nagente " + device.encode())
                paths.append(str(path))
            return paths

        def fake_scan(device, output):
            Path(output).write_bytes(b"%PDF-1.4\numa")

        registry = SimpleNamespace(
            scanner_capabilities=lambda: {"backend": "composite", "members": ["naps2"]},
            list_scanners=lambda **_kwargs: SimpleNamespace(
                devices=[{"device": "twain|EPSON", "description": "EPSON", "source": "local"}],
                warnings=[],
                discovery=[],
                discovery_summary="1",
            ),
            scan_pdf=fake_scan,
            scan_batch_split_pdf=fake_batch,
        )
        self.server = agent.make_server(
            "127.0.0.1", 0, token=self.TOKEN, origins={self.ORIGIN}, registry=registry
        )
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()

    def _request(self, method, path, *, headers=None, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = json.dumps(body) if body is not None else None
        merged = dict(headers or {})
        if payload is not None:
            merged["Content-Type"] = "application/json"
        connection.request(method, path, body=payload, headers=merged)
        response = connection.getresponse()
        data = response.read()
        result = (response.status, {k.lower(): v for k, v in response.getheaders()}, data)
        connection.close()
        return result

    def _auth(self, **extra):
        return {"Origin": self.ORIGIN, "Authorization": "Bearer %s" % self.TOKEN, **extra}

    def test_health_with_cors_and_without_token(self):
        status, headers, data = self._request("GET", "/health", headers={"Origin": self.ORIGIN})
        payload = json.loads(data)
        self.assertEqual(status, 200)
        self.assertEqual(headers["access-control-allow-origin"], self.ORIGIN)
        self.assertEqual(payload["agent"], "redged-scan-agent")
        self.assertFalse(payload["authorized"])
        self.assertIn("scan", payload.get("capabilities", []))
        self.assertTrue(payload.get("station_id"))
        self.assertIn("platform_details", payload)
        self.assertIn("os_label", payload["platform_details"])

    def test_config_dir_uses_programdata_when_machine_marker_present(self):
        agent = _load_agent_module()
        with tempfile.TemporaryDirectory() as tmp:
            machine = Path(tmp) / "RedGED" / ".redged-agent"
            machine.mkdir(parents=True)
            (machine / "machine.json").write_text('{"scope":"machine"}', encoding="utf-8")
            with patch.dict(os.environ, {"AGENT_CONFIG_DIR": "", "PROGRAMDATA": str(Path(tmp))}, clear=False):
                if sys.platform == "win32":
                    resolved = agent.config_dir()
                    self.assertTrue(str(resolved).replace("\\", "/").endswith("RedGED/.redged-agent"))
                else:
                    # Em Linux o agente continua no home do usuario.
                    self.assertEqual(agent.config_dir(), Path.home() / ".redged-agent")

    def test_config_dir_uses_localappdata_for_user_scope(self):
        agent = _load_agent_module()
        if sys.platform != "win32":
            self.skipTest("Escopo usuario e especifico do Windows")
        with tempfile.TemporaryDirectory() as app_root, tempfile.TemporaryDirectory() as local_app:
            (Path(app_root) / "install-scope.json").write_text('{"scope":"user"}', encoding="utf-8")
            exe = Path(app_root) / "redged-agent.exe"
            exe.write_bytes(b"")
            with patch.object(agent, "app_dir", return_value=Path(app_root)), patch.dict(
                os.environ,
                {
                    "AGENT_CONFIG_DIR": "",
                    "LOCALAPPDATA": local_app,
                    "PROGRAMDATA": local_app + "_pd",
                },
                clear=False,
            ):
                resolved = agent.config_dir()
                self.assertEqual(resolved, Path(local_app) / "RedGED" / ".redged-agent")
                self.assertEqual(agent.read_install_scope(), "user")

    def test_health_includes_install_scope_in_platform_details(self):
        _status, _headers, data = self._request("GET", "/health", headers={"Origin": self.ORIGIN})
        payload = json.loads(data)
        scope = payload.get("platform_details", {}).get("install_scope")
        self.assertIn(scope, ("user", "machine", "unknown", ""))

    def test_health_reports_authorized_with_valid_token(self):
        _status, _headers, data = self._request("GET", "/health", headers=self._auth())
        self.assertTrue(json.loads(data)["authorized"])

    def test_disallowed_origin_is_blocked(self):
        status, headers, _data = self._request(
            "GET", "/health", headers={"Origin": "http://evil.example"}
        )
        self.assertEqual(status, 403)
        self.assertNotIn("access-control-allow-origin", headers)

    def test_preflight_includes_private_network_access(self):
        status, headers, _data = self._request(
            "OPTIONS",
            "/scan-batch",
            headers={
                "Origin": self.ORIGIN,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
                "Access-Control-Request-Private-Network": "true",
            },
        )
        self.assertEqual(status, 204)
        self.assertEqual(headers["access-control-allow-private-network"], "true")
        self.assertIn("Authorization", headers["access-control-allow-headers"])

    def test_preflight_from_unknown_origin_is_rejected(self):
        status, headers, _data = self._request(
            "OPTIONS", "/devices", headers={"Origin": "http://evil.example"}
        )
        self.assertEqual(status, 403)
        self.assertNotIn("access-control-allow-private-network", headers)

    def test_pair_returns_token_for_allowed_origin(self):
        status, headers, data = self._request(
            "POST", "/pair", headers={"Origin": self.ORIGIN}
        )
        payload = json.loads(data)
        self.assertEqual(status, 200)
        self.assertEqual(headers["access-control-allow-origin"], self.ORIGIN)
        self.assertEqual(payload["token"], self.TOKEN)
        self.assertTrue(payload.get("station_id"))

    def test_pair_rejects_unknown_origin(self):
        status, _headers, _data = self._request(
            "POST", "/pair", headers={"Origin": "http://evil.example"}
        )
        self.assertEqual(status, 403)

    def test_devices_require_token(self):
        status, _h, _d = self._request("GET", "/devices", headers={"Origin": self.ORIGIN})
        self.assertEqual(status, 401)
        status, _h, _d = self._request(
            "GET", "/devices", headers={"Origin": self.ORIGIN, "Authorization": "Bearer errado"}
        )
        self.assertEqual(status, 401)

    def test_devices_are_marked_as_workstation(self):
        status, _h, data = self._request("GET", "/devices?deep=1", headers=self._auth())
        payload = json.loads(data)
        self.assertEqual(status, 200)
        self.assertEqual(payload["devices"][0]["location"], "workstation")

    def test_scan_batch_returns_pdfs_in_base64(self):
        status, _h, data = self._request(
            "POST",
            "/scan-batch",
            headers=self._auth(),
            body={"device": "twain|EPSON", "source": "feeder", "dpi": 300},
        )
        payload = json.loads(data)
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 2)
        first = base64.b64decode(payload["pages"][0]["content_base64"])
        self.assertTrue(first.startswith(b"%PDF"))
        self.assertEqual(payload["pages"][0]["filename"], "guia-001.pdf")

    def test_single_scan_and_validation(self):
        status, _h, data = self._request(
            "POST", "/scan", headers=self._auth(), body={"device": "twain|EPSON"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["count"], 1)
        status, _h, _d = self._request("POST", "/scan", headers=self._auth(), body={})
        self.assertEqual(status, 400)

    def test_foreign_host_header_is_rejected_against_dns_rebinding(self):
        status, _h, _d = self._request(
            "GET", "/health", headers={"Host": "evil.example:8765", "Origin": self.ORIGIN}
        )
        self.assertEqual(status, 403)

    def test_shim_loads_shared_backends_without_django(self):
        script = (
            "import sys; sys.path.insert(0, %r);"
            "from backends_shim import load_registry;"
            "r = load_registry();"
            "print(r.scanner_capabilities()['backend'])" % str(AGENT_DIR)
        )
        env = {**os.environ, "AGENT_CONFIG_DIR": tempfile.gettempdir()}
        env.pop("DJANGO_SETTINGS_MODULE", None)
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=str(AGENT_DIR),
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(result.stdout.strip(), ("composite", "sane", "escl", "naps2"))


class FrozenShimTests(SimpleTestCase):
    """O Setup.exe (PyInstaller) nao tem backend/ nem Django: o shim usa vendor/ e stubs."""

    def test_shim_in_frozen_mode_uses_vendor_and_stubs_subprocess_win(self):
        backend_core = AGENT_DIR.parent / "backend" / "core"
        with tempfile.TemporaryDirectory() as tmp:
            vendor = Path(tmp) / "vendor"
            (vendor / "core").mkdir(parents=True)
            (vendor / "core" / "__init__.py").write_text("", encoding="utf-8")
            import shutil

            shutil.copytree(backend_core / "scanner_backends", vendor / "core" / "scanner_backends")
            # Simula o bundle: vendor/ sem subprocess_win.py (o shim precisa fornecer o stub).
            script = (
                "import sys; sys.frozen = True; sys._MEIPASS = %r; sys.path.insert(0, %r);"
                "import backends_shim as s;"
                "r = s.load_registry();"
                "import core.subprocess_win as sw;"
                "print(r.scanner_capabilities()['backend'], callable(sw.subprocess_run_kwargs))"
                % (tmp, str(AGENT_DIR))
            )
            env = {**os.environ, "AGENT_CONFIG_DIR": tmp}
            env.pop("DJANGO_SETTINGS_MODULE", None)
            result = subprocess.run(
                [sys.executable, "-c", script],
                capture_output=True,
                text=True,
                timeout=90,
                cwd=tmp,
                env=env,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.strip().endswith("True"), result.stdout)


class AutoDiscoveryPolicyTests(SimpleTestCase):
    def test_auto_discovery_enables_mdns_and_subnet(self):
        from core.scanner_backends import escl_probe

        with patch.dict(
            os.environ,
            {
                "REDGED_SCANNER_AUTO_DISCOVERY": "1",
                "REDGED_ESCL_ENABLE_MDNS": "0",
                "REDGED_ESCL_SUBNET_PROBE": "0",
            },
            clear=False,
        ):
            self.assertTrue(escl_probe.scanner_auto_discovery())
            self.assertTrue(escl_probe.escl_mdns_enabled())
            self.assertTrue(escl_probe.escl_subnet_probe_enabled())
            self.assertTrue(escl_probe.should_probe_subnet(deep_network=False))

    def test_without_auto_discovery_mdns_stays_off_by_default(self):
        from core.scanner_backends import escl_probe

        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(escl_probe.scanner_auto_discovery())
            self.assertFalse(escl_probe.escl_mdns_enabled())


class RedirectEsclProbeTests(SimpleTestCase):
    _CAP_XML = (
        b'<?xml version="1.0"?><scan:ScannerCapabilities '
        b'xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03" '
        b'xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">'
        b"<pwg:MakeAndModel>HP LaserJet Pro MFP 432fdn</pwg:MakeAndModel>"
        b"</scan:ScannerCapabilities>"
    )

    def test_probe_follows_redirect_to_capabilities(self):
        from core.scanner_backends.escl_probe import probe_escl_base

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return None

            def do_GET(self):
                if self.path.rstrip("/") in ("", "/eSCL"):
                    self.send_response(302)
                    self.send_header("Location", "/eSCL/ScannerCapabilities")
                    self.end_headers()
                    return
                if "ScannerCapabilities" in self.path:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/xml")
                    body = RedirectEsclProbeTests._CAP_XML
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            found = probe_escl_base("http://127.0.0.1:%s/eSCL/" % port, timeout=3.0)
        finally:
            httpd.shutdown()
            httpd.server_close()
        self.assertIsNotNone(found)
        self.assertIn("127.0.0.1", found or "")


class NetworkDiscoveryCacheTests(SimpleTestCase):
    def test_store_and_reuse_within_ttl(self):
        from core.scanner_backends.discovery_network_cache import (
            clear_network_cache,
            get_network_cache,
            store_network_cache,
        )

        clear_network_cache()
        store_network_cache(
            ["http://10.1.5.20/eSCL/"],
            [{"step": "escl_mdns", "count": 1, "status": "ok", "duration_ms": 1}],
        )
        cached = get_network_cache()
        self.assertIsNotNone(cached)
        self.assertEqual(cached.urls[0], "http://10.1.5.20/eSCL/")
        clear_network_cache()
        self.assertIsNone(get_network_cache())


class SubnetBudgetTests(SimpleTestCase):
    def test_dead_hosts_finish_within_budget(self):
        import ipaddress
        import time

        from core.scanner_backends import escl_probe

        def slow_open(host, timeout):
            time.sleep(5)  # host "pendurado"
            return []

        with patch.dict(os.environ, {"REDGED_SCANNER_AUTO_DISCOVERY": "1"}), patch.object(
            escl_probe, "_open_schemes", side_effect=slow_open
        ):
            started = time.monotonic()
            urls, exceeded = escl_probe.discover_on_subnets_ex(
                [ipaddress.IPv4Network("10.99.0.0/28")],
                budget_sec=1.0,
                workers=2,
            )
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertEqual(urls, [])
        self.assertTrue(exceeded)

    def test_hosts_without_open_ports_skip_http_probe(self):
        import ipaddress

        from core.scanner_backends import escl_probe

        with patch.dict(os.environ, {"REDGED_SCANNER_AUTO_DISCOVERY": "1"}), patch.object(
            escl_probe, "_open_schemes", return_value=[]
        ), patch.object(escl_probe, "probe_escl_base") as probe:
            urls, exceeded = escl_probe.discover_on_subnets_ex(
                [ipaddress.IPv4Network("10.99.0.0/29")], budget_sec=5.0
            )
        probe.assert_not_called()
        self.assertEqual(urls, [])
        self.assertFalse(exceeded)

    def test_open_host_is_reported(self):
        import ipaddress

        from core.scanner_backends import escl_probe

        def fake_probe(url, timeout=None):
            return "http://10.99.0.2/eSCL/" if "10.99.0.2/" in url else None

        with patch.dict(os.environ, {"REDGED_SCANNER_AUTO_DISCOVERY": "1"}), patch.object(
            escl_probe,
            "_open_schemes",
            side_effect=lambda host, timeout: ["http"] if host == "10.99.0.2" else [],
        ), patch.object(escl_probe, "probe_escl_base", side_effect=fake_probe):
            urls, _exceeded = escl_probe.discover_on_subnets_ex(
                [ipaddress.IPv4Network("10.99.0.0/28")], budget_sec=5.0
            )
        self.assertEqual(urls, ["http://10.99.0.2/eSCL/"])


class SingleFlightTests(SimpleTestCase):
    def test_concurrent_listings_share_one_network_scan(self):
        import time

        from core.scanner_backends import escl_native
        from core.scanner_backends.discovery_network_cache import clear_network_cache

        clear_network_cache()
        calls = {"subnet": 0}

        def fake_subnet():
            calls["subnet"] += 1
            time.sleep(0.4)
            return [], False

        backend = EsclNativeScannerBackend()
        results: list[object] = []

        def run():
            results.append(backend.list_devices(deep_network=True, force_mdns=False))

        with patch.dict(
            os.environ,
            {
                "REDGED_SCANNER_AUTO_DISCOVERY": "1",
                "REDGED_ESCL_ENABLE_MDNS": "0",
                "REDGED_SCANNER_DISCOVERY_CACHE_SEC": "60",
            },
        ), patch.object(escl_native, "discover_on_subnets_ex", side_effect=fake_subnet), patch.object(
            escl_native, "mdns_discover_urls", return_value=[]
        ), patch.object(
            escl_native, "get_escl_manual_urls", return_value=[]
        ), patch.object(
            escl_native, "get_escl_network_hosts", return_value=[]
        ):
            threads = [threading.Thread(target=run) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
        clear_network_cache()
        self.assertEqual(len(results), 3)
        self.assertEqual(calls["subnet"], 1)


class NapsDedupTests(SimpleTestCase):
    def test_composite_tells_naps2_to_skip_network_when_escl_present(self):
        naps2 = MagicMock()
        naps2.list_devices.return_value = ([], [])
        escl = MagicMock()
        escl.list_devices.return_value = ([], [])
        composite = CompositeScannerBackend({"escl": escl, "naps2": naps2})
        composite.list_devices(deep_network=True)
        self.assertTrue(naps2.list_devices.call_args.kwargs.get("skip_network"))

    def test_local_only_skips_escl_member(self):
        naps2 = MagicMock()
        naps2.list_devices.return_value = ([], [])
        escl = MagicMock()
        composite = CompositeScannerBackend({"escl": escl, "naps2": naps2})
        composite.list_devices(local_only=True)
        escl.list_devices.assert_not_called()
        self.assertTrue(naps2.list_devices.call_args.kwargs.get("skip_network"))