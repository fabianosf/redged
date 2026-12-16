import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from core.scanner_backends.base import ScannerDevice
from core.scanner_backends.escl_probe import normalize_escl_url, probe_escl_base
from core.scanner_backends.composite import build_composite_warnings
from core.scanner_backends.naps2 import (
    Naps2ScannerBackend,
    _parse_listdevices_output,
    build_scanner_warnings,
    decode_device,
    encode_device,
)
from core.scanner_backends.presence_win import (
    names_match,
    parse_pnp_output,
    unplugged_warning,
    verify_twain_presence,
)
from core.scanner_backends.registry import (
    ScannerDiscoveryResult,
    get_active_scanner_backend,
    list_scanners,
)


class EsclProbeTests(SimpleTestCase):
    def test_normalize_escl_url_adds_path(self):
        self.assertEqual(
            normalize_escl_url("http://192.168.1.10"),
            "http://192.168.1.10/eSCL/",
        )

    def test_probe_escl_base_detects_capabilities(self):
        class FakeResponse:
            status = 200
            headers = {"Content-Type": "application/xml"}

            def read(self, _size=-1):
                return b"<scan:ScannerCapabilities><pwg:MakeAndModel>Test MFP</pwg:MakeAndModel></scan:ScannerCapabilities>"

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch("urllib.request.urlopen", return_value=FakeResponse()):
            url = probe_escl_base("http://10.0.0.8/eSCL/")
        self.assertEqual(url, "http://10.0.0.8/eSCL/")


class Naps2ParseTests(SimpleTestCase):
    def test_parse_listdevices_skips_headers(self):
        output = "Using TWAIN driver\n  HP ScanJet\n  Epson DS-860\n"
        devices = _parse_listdevices_output(output, "twain")
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0].device, encode_device("twain", "HP ScanJet"))
        self.assertEqual(devices[0].backend, "naps2")

    def test_decode_device_with_driver_prefix(self):
        self.assertEqual(decode_device("wia|Canon LiDE"), ("wia", "Canon LiDE"))
        self.assertEqual(decode_device("plain-name"), ("twain", "plain-name"))
        self.assertEqual(
            decode_device("http://192.168.1.10/eSCL/"),
            ("escl", "http://192.168.1.10/eSCL/"),
        )

    def test_escl_devices_marked_network(self):
        output = "MFP LAN\n"
        devices = _parse_listdevices_output(output, "escl")
        self.assertEqual(devices[0].source, "network")
        self.assertIn("REDE/eSCL", devices[0].description)

    def test_parse_listdevices_ignores_exception_lines(self):
        output = (
            "EPSON L3150\n"
            "Exceção Sem Tratamento: System.UnauthorizedAccessException: acesso negado\n"
            "   em NAPS2.Paths.get_AppData()\n"
        )
        devices = _parse_listdevices_output(output, "twain")
        self.assertEqual([item.device for item in devices], [encode_device("twain", "EPSON L3150")])


NAPS2_CRASH_OUTPUT = (
    "Exceção Sem Tratamento: System.Reflection.TargetInvocationException: Uma exceção foi acionada "
    "pelo destino de uma chamada. ---> System.UnauthorizedAccessException: O acesso ao caminho "
    "'C:\\Program Files\\RedGED Agent\\Data' foi negado.\n"
    "   em System.IO.__Error.WinIOError(Int32 errorCode, String maybeFullPath)\n"
    "   em NAPS2.Paths.EnsureFolderExists(String folderPath)\n"
    "   em NAPS2.Paths.get_AppData()\n"
    "   em Autofac.ContainerBuilder.Build(ContainerBuildOptions options)\n"
)


class Naps2CrashTests(SimpleTestCase):
    def test_failed_listdevices_returns_no_devices_and_error_entry(self):
        backend = Naps2ScannerBackend(Path("C:/NAPS2/NAPS2.Console.exe"))
        crash = MagicMock(stdout="", stderr=NAPS2_CRASH_OUTPUT, returncode=-532462766)
        with patch.object(backend, "_run", return_value=crash):
            devices, entry = backend._list_driver_devices("twain", timeout=45)
        self.assertEqual(devices, [])
        self.assertEqual(entry["status"], "error")
        self.assertTrue(entry["detail"].startswith("System.UnauthorizedAccessException"))
        self.assertNotIn(" em ", entry["detail"])

    def test_crash_on_all_local_drivers_yields_readable_warning(self):
        backend = Naps2ScannerBackend(Path("C:/NAPS2/NAPS2.Console.exe"))
        crash = MagicMock(stdout="", stderr=NAPS2_CRASH_OUTPUT, returncode=1)
        with patch(
            "core.scanner_backends.naps2.configured_naps2_drivers",
            return_value=("twain", "wia"),
        ), patch.object(backend, "_run", return_value=crash):
            devices, discovery = backend.list_devices(skip_network=True)
        self.assertEqual(devices, [])
        warnings = build_scanner_warnings(
            discovery, deep_network=False, network_device_count=0, device_count=0
        )
        self.assertEqual(len(warnings), 2)
        self.assertIn("O NAPS2 falhou ao listar scanners locais (TWAIN)", warnings[0])
        self.assertIn("UnauthorizedAccessException", warnings[0])
        composite = build_composite_warnings(
            discovery,
            deep_network=False,
            network_device_count=0,
            device_count=0,
            local_only=True,
        )
        self.assertTrue(any("(WIA)" in item for item in composite))


class Naps2SubprocessTests(SimpleTestCase):
    def test_list_devices_merges_drivers(self):
        backend = Naps2ScannerBackend(Path("C:/NAPS2/NAPS2.Console.exe"))
        twain_out = MagicMock(stdout="Scanner A\nScanner C\n", stderr="", returncode=0)
        wia_out = MagicMock(stdout="Scanner B\n", stderr="", returncode=0)

        with patch(
            "core.scanner_backends.naps2.configured_naps2_drivers",
            return_value=("twain", "wia"),
        ), patch(
            "core.scanner_backends.naps2.get_escl_manual_urls",
            return_value=[],
        ), patch(
            "core.scanner_backends.naps2.get_escl_network_hosts",
            return_value=[],
        ), patch.object(backend, "_run", side_effect=[twain_out, wia_out]) as run:
            devices, discovery = backend.list_devices()

        self.assertEqual(len(devices), 3)
        ids = {item.device for item in devices}
        self.assertEqual(
            ids,
            {
                encode_device("twain", "Scanner A"),
                encode_device("twain", "Scanner C"),
                encode_device("wia", "Scanner B"),
            },
        )
        self.assertEqual(run.call_count, 2)
        run.assert_any_call("--listdevices", "--driver", "twain", timeout=45)
        run.assert_any_call("--listdevices", "--driver", "wia", timeout=45)
        self.assertEqual(len(discovery), 3)

    def test_list_devices_includes_escl_and_manual_urls(self):
        backend = Naps2ScannerBackend(Path("C:/NAPS2/NAPS2.Console.exe"))
        escl_out = MagicMock(stdout="Network MFP\n", stderr="", returncode=0)

        with patch(
            "core.scanner_backends.naps2.configured_naps2_drivers",
            return_value=("escl",),
        ), patch(
            "core.scanner_backends.naps2.get_escl_manual_urls",
            return_value=["http://10.0.0.5/eSCL/"],
        ), patch(
            "core.scanner_backends.naps2.get_escl_network_hosts",
            return_value=[],
        ), patch(
            "core.scanner_backends.naps2.escl_mdns_enabled",
            return_value=True,
        ), patch.object(backend, "_run", return_value=escl_out):
            devices, _discovery = backend.list_devices()

        ids = {item.device for item in devices}
        self.assertIn(encode_device("escl", "Network MFP"), ids)
        self.assertIn(encode_device("escl", "http://10.0.0.5/eSCL/"), ids)

    def test_list_devices_continues_when_one_driver_fails(self):
        backend = Naps2ScannerBackend(Path("C:/NAPS2/NAPS2.Console.exe"))
        wia_out = MagicMock(stdout="Scanner B\n", stderr="", returncode=0)

        with patch(
            "core.scanner_backends.naps2.configured_naps2_drivers",
            return_value=("twain", "wia"),
        ), patch(
            "core.scanner_backends.naps2.get_escl_manual_urls",
            return_value=[],
        ), patch(
            "core.scanner_backends.naps2.get_escl_network_hosts",
            return_value=[],
        ), patch.object(
            backend,
            "_run",
            side_effect=[RuntimeError("twain timeout"), wia_out],
        ):
            devices, discovery = backend.list_devices()

        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].device, encode_device("wia", "Scanner B"))
        twain_entry = next(item for item in discovery if item["step"] == "twain")
        self.assertEqual(twain_entry["status"], "error")

    def test_deep_network_runs_escl_first_with_longer_timeout(self):
        backend = Naps2ScannerBackend(Path("C:/NAPS2/NAPS2.Console.exe"))
        escl_out = MagicMock(stdout="MFP\n", stderr="", returncode=0)
        twain_out = MagicMock(stdout="USB\n", stderr="", returncode=0)

        with patch(
            "core.scanner_backends.naps2.configured_naps2_drivers",
            return_value=("escl", "twain"),
        ), patch(
            "core.scanner_backends.naps2.get_escl_manual_urls",
            return_value=[],
        ), patch(
            "core.scanner_backends.naps2.get_escl_network_hosts",
            return_value=[],
        ), patch(
            "core.scanner_backends.naps2.escl_subnet_probe_enabled",
            return_value=False,
        ), patch(
            "core.scanner_backends.naps2.escl_mdns_enabled",
            return_value=True,
        ), patch(
            "core.scanner_backends.naps2.escl_mdns_timeout",
            return_value=18.0,
        ), patch.object(
            backend, "_run", side_effect=[escl_out, twain_out]
        ) as run:
            backend.list_devices(deep_network=True)

        escl_calls = [
            call
            for call in run.call_args_list
            if call[0][:3] == ("--listdevices", "--driver", "escl")
        ]
        self.assertEqual(len(escl_calls), 1)
        self.assertEqual(escl_calls[0][1]["timeout"], 18.0)

    def test_skip_mdns_skips_naps2_escl_list(self):
        backend = Naps2ScannerBackend(Path("C:/NAPS2/NAPS2.Console.exe"))

        with patch(
            "core.scanner_backends.naps2.configured_naps2_drivers",
            return_value=("escl",),
        ), patch(
            "core.scanner_backends.naps2.get_escl_manual_urls",
            return_value=[],
        ), patch(
            "core.scanner_backends.naps2.get_escl_network_hosts",
            return_value=[],
        ), patch(
            "core.scanner_backends.naps2.escl_mdns_enabled",
            return_value=False,
        ), patch.object(backend, "_run") as run:
            _devices, discovery = backend.list_devices(deep_network=True)

        run.assert_not_called()
        escl_entry = next(item for item in discovery if item["step"] == "escl")
        self.assertEqual(escl_entry["status"], "skipped")

    def test_mdns_timeout_warning_is_friendly(self):
        from core.scanner_backends.naps2 import build_scanner_warnings

        discovery = [
            {
                "step": "escl",
                "status": "error",
                "detail": "A operacao com o NAPS2 excedeu o tempo limite.",
                "count": 0,
            },
        ]
        with patch(
            "core.scanner_backends.naps2.get_escl_network_hosts",
            return_value=[],
        ), patch(
            "core.scanner_backends.naps2.escl_subnet_probe_enabled",
            return_value=False,
        ):
            warnings = build_scanner_warnings(
                discovery,
                deep_network=True,
                network_device_count=0,
            )
        self.assertTrue(any("mDNS) indisponivel" in w for w in warnings))

    def test_escl_mdns_disabled_by_default(self):
        from core.scanner_backends.escl_probe import escl_mdns_enabled

        with patch.dict("os.environ", {}, clear=True):
            self.assertFalse(escl_mdns_enabled())

    def test_network_hosts_add_probed_urls(self):
        backend = Naps2ScannerBackend(Path("C:/NAPS2/NAPS2.Console.exe"))
        empty = MagicMock(stdout="", stderr="", returncode=0)

        with patch(
            "core.scanner_backends.naps2.configured_naps2_drivers",
            return_value=("twain",),
        ), patch(
            "core.scanner_backends.naps2.get_escl_manual_urls",
            return_value=[],
        ), patch(
            "core.scanner_backends.naps2.get_escl_network_hosts",
            return_value=["192.168.1.99"],
        ), patch(
            "core.scanner_backends.naps2.hosts_to_escl_urls",
            return_value=["http://192.168.1.99/eSCL/"],
        ), patch.object(backend, "_run", return_value=empty):
            devices, discovery = backend.list_devices()

        self.assertIn(
            encode_device("escl", "http://192.168.1.99/eSCL/"),
            {item.device for item in devices},
        )
        host_step = next(item for item in discovery if item["step"] == "escl_probe_hosts")
        self.assertEqual(host_step["count"], 1)

    def test_scan_batch_split_pdf_collects_pdfs(self):
        backend = Naps2ScannerBackend(Path("C:/NAPS2/NAPS2.Console.exe"))
        ok = MagicMock(returncode=0, stdout="", stderr="")

        def write_pdfs(*args, **kwargs):
            out_arg = args[1]
            out_path = Path(out_arg)
            (out_path.parent / "guia.pdf").write_bytes(b"%PDF-1.4\n1")
            (out_path.parent / "guia (2).pdf").write_bytes(b"%PDF-1.4\n2")
            return ok

        with tempfile.TemporaryDirectory() as tmp_dir, patch.object(
            backend, "_run", side_effect=write_pdfs
        ):
            paths = backend.scan_batch_split_pdf(
                "twain|Scanner",
                tmp_dir,
                source="feeder",
                dpi=200,
            )

        self.assertEqual(len(paths), 2)

    def test_scan_to_pdf_invokes_console(self):
        backend = Naps2ScannerBackend(Path("C:/NAPS2/NAPS2.Console.exe"))
        ok = MagicMock(returncode=0, stdout="", stderr="")

        with patch.object(backend, "_run", return_value=ok) as run:
            with patch("core.scanner_backends.naps2.Path.is_file", return_value=True):
                backend.scan_to_pdf("twain|My Scanner", "C:/tmp/out.pdf")

        run.assert_called_once()
        args = run.call_args[0]
        self.assertIn("-o", args)
        self.assertIn("C:/tmp/out.pdf", args)
        self.assertIn("--device", args)
        self.assertIn("My Scanner", args)


class RegistryListTests(SimpleTestCase):
    def test_list_scanners_sorted_by_description(self):
        dev_b = MagicMock()
        dev_b.as_dict.return_value = {
            "device": "b",
            "description": "Zebra Scanner",
            "source": "local",
        }
        dev_a = MagicMock()
        dev_a.as_dict.return_value = {
            "device": "a",
            "description": "Alpha Scanner",
            "source": "network",
        }
        backend = MagicMock()
        backend.name = "naps2"
        backend.list_devices.return_value = ([dev_b, dev_a], [])
        with patch(
            "core.scanner_backends.registry.get_active_scanner_backend",
            return_value=backend,
        ):
            result = list_scanners()
        self.assertEqual(result.devices[0]["description"], "Alpha Scanner")
        self.assertEqual(result.network_device_count, 1)


def _twain(name):
    return ScannerDevice(
        device="twain|%s" % name,
        description="%s (TWAIN)" % name,
        backend="naps2",
        driver="twain",
        source="local",
    )


def _wia(name):
    return ScannerDevice(
        device="wia|%s" % name,
        description="%s (WIA)" % name,
        backend="naps2",
        driver="wia",
        source="local",
    )


class PresenceCheckTests(SimpleTestCase):
    def test_parse_pnp_output_accepts_object_or_list(self):
        single = '{"Name":"EPSON ES-400","Status":"OK","PNPDeviceID":"USB\\\\VID_04B8"}'
        self.assertEqual(parse_pnp_output(single)[0]["name"], "EPSON ES-400")
        many = '[{"Name":"A","Status":"OK"},{"Name":"B","Status":"OK"}]'
        self.assertEqual([item["name"] for item in parse_pnp_output(many)], ["A", "B"])
        self.assertEqual(parse_pnp_output(""), [])
        self.assertEqual(parse_pnp_output("nao e json"), [])

    def test_names_match_distinguishes_similar_models(self):
        self.assertTrue(names_match("EPSON ES-400 (TWAIN)", "EPSON ES-400"))
        self.assertTrue(names_match("EPSON ES-400", "ES-400"))
        self.assertFalse(names_match("EPSON ES-400II", "EPSON ES-400"))
        self.assertFalse(names_match("TWAIN", "EPSON ES-400"))

    def test_twain_without_hardware_is_removed(self):
        devices = [_twain("EPSON ES-400"), _twain("EPSON ES-400II")]
        kept, removed, connected = verify_twain_presence(devices, [], [])
        self.assertEqual(kept, [])
        self.assertEqual(len(removed), 2)
        self.assertEqual(set(connected.values()), {False})
        warning = unplugged_warning(removed)
        self.assertIn("EPSON ES-400, EPSON ES-400II", warning)
        self.assertNotIn("(TWAIN)", warning)
        self.assertIn("nenhum scanner esta conectado", warning)

    def test_camera_does_not_count_as_scanner(self):
        devices = [_twain("EPSON ES-400")]
        kept, removed, connected = verify_twain_presence(
            devices, ["Integrated Webcam", "HD Camera"], []
        )
        self.assertEqual(kept, [])
        self.assertEqual(len(removed), 1)
        self.assertEqual(connected["twain|EPSON ES-400"], False)

    def test_twain_with_matching_pnp_device_is_connected(self):
        devices = [_twain("EPSON ES-400"), _twain("EPSON ES-400II")]
        kept, removed, connected = verify_twain_presence(devices, ["EPSON ES-400"], [])
        self.assertEqual([item.device for item in kept], ["twain|EPSON ES-400", "twain|EPSON ES-400II"])
        self.assertEqual(removed, [])
        self.assertIs(connected["twain|EPSON ES-400"], True)
        # Ha hardware presente mas o nome nao bate: nao da para afirmar, entao fica.
        self.assertIsNone(connected["twain|EPSON ES-400II"])

    def test_wia_listing_counts_as_present_hardware(self):
        devices = [_twain("Brother DS-640"), _wia("Brother DS-640")]
        kept, removed, connected = verify_twain_presence(devices, [], ["Brother DS-640 (WIA)"])
        self.assertEqual(len(kept), 2)
        self.assertEqual(removed, [])
        self.assertIs(connected["twain|Brother DS-640"], True)

    def test_network_devices_are_untouched(self):
        network = ScannerDevice(
            device="escl|http://10.0.0.5/eSCL",
            description="MFP",
            backend="naps2",
            driver="escl",
            source="network",
        )
        kept, removed, _ = verify_twain_presence([network], [], [])
        self.assertEqual(kept, [network])
        self.assertEqual(removed, [])


class RegistryPresenceTests(SimpleTestCase):
    def _backend(self, devices):
        backend = MagicMock()
        backend.name = "naps2"
        backend.list_devices.return_value = (devices, [])
        return backend

    def test_local_only_hides_unplugged_twain_and_warns(self):
        backend = self._backend([_twain("EPSON ES-400"), _twain("EPSON ES-400II")])
        with patch(
            "core.scanner_backends.registry.get_active_scanner_backend",
            return_value=backend,
        ), patch(
            "core.scanner_backends.registry.presence_check_supported",
            return_value=True,
        ), patch(
            "core.scanner_backends.registry.list_present_imaging_devices",
            return_value=([], {"step": "pnp_presence", "count": 0, "duration_ms": 1, "status": "ok"}),
        ):
            result = list_scanners(local_only=True)
        self.assertEqual(result.devices, [])
        self.assertTrue(result.warnings)
        self.assertIn("nenhum scanner esta conectado", result.warnings[0])
        self.assertEqual(result.discovery_summary, result.warnings[0])
        self.assertEqual(result.discovery[-1]["step"], "pnp_presence")

    def test_local_only_keeps_connected_twain(self):
        backend = self._backend([_twain("EPSON ES-400")])
        with patch(
            "core.scanner_backends.registry.get_active_scanner_backend",
            return_value=backend,
        ), patch(
            "core.scanner_backends.registry.presence_check_supported",
            return_value=True,
        ), patch(
            "core.scanner_backends.registry.list_present_imaging_devices",
            return_value=(
                [{"name": "EPSON ES-400", "status": "OK", "pnp_id": "USB\\VID_04B8"}],
                {"step": "pnp_presence", "count": 1, "duration_ms": 1, "status": "ok"},
            ),
        ):
            result = list_scanners(local_only=True)
        self.assertEqual(len(result.devices), 1)
        self.assertIs(result.devices[0]["connected"], True)
        self.assertFalse(any("nenhum scanner esta conectado" in w for w in result.warnings))

    def test_probe_error_keeps_driver_list(self):
        backend = self._backend([_twain("EPSON ES-400")])
        with patch(
            "core.scanner_backends.registry.get_active_scanner_backend",
            return_value=backend,
        ), patch(
            "core.scanner_backends.registry.presence_check_supported",
            return_value=True,
        ), patch(
            "core.scanner_backends.registry.list_present_imaging_devices",
            return_value=([], {"step": "pnp_presence", "count": 0, "duration_ms": 1, "status": "error", "detail": "x"}),
        ):
            result = list_scanners(local_only=True)
        self.assertEqual(len(result.devices), 1)
        self.assertNotIn("connected", result.devices[0])

    def test_full_listing_does_not_probe(self):
        backend = self._backend([_twain("EPSON ES-400")])
        with patch(
            "core.scanner_backends.registry.get_active_scanner_backend",
            return_value=backend,
        ), patch(
            "core.scanner_backends.registry.list_present_imaging_devices",
        ) as probe:
            result = list_scanners()
        probe.assert_not_called()
        self.assertEqual(len(result.devices), 1)


class ScannerRegistryTests(SimpleTestCase):
    def test_forced_naps2_without_exe_raises(self):
        with patch(
            "core.scanner_backends.registry._configured_backend_name",
            return_value="naps2",
        ), patch(
            "core.scanner_backends.registry._naps2_console_override",
            return_value="",
        ), patch(
            "core.scanner_backends.registry.resolve_naps2_console",
            return_value=None,
        ), patch(
            "core.scanner_backends.naps2.resolve_naps2_console",
            return_value=None,
        ):
            with self.assertRaises(RuntimeError):
                get_active_scanner_backend()
