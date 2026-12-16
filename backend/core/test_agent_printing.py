"""Deteccao de impressoras/dispositivos do agente (Windows e Linux) com saidas simuladas."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

AGENT_DIR = Path(__file__).resolve().parents[2] / "agent"
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

import printing  # noqa: E402


def completed(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr=stderr)


class WindowsDetectionTests(SimpleTestCase):
    def detect(self, payload):
        with patch.object(printing, "_run", return_value=completed(json.dumps(payload))), patch.object(
            printing, "sys", SimpleNamespace(platform="win32")
        ):
            return printing.detect_printing()

    def test_lists_queues_default_status_and_virtual(self):
        result = self.detect(
            {
                "printers": [
                    {"Name": "HP LaserJet P1102", "PortName": "USB001", "DriverName": "HP LaserJet P1102",
                     "Default": True, "Offline": False, "Status": 3},
                    {"Name": "Microsoft Print to PDF", "PortName": "PORTPROMPT:", "DriverName": "Microsoft Print To PDF",
                     "Default": False, "Offline": False, "Status": 3},
                    {"Name": "Fila Rede", "PortName": "IP_10.0.0.5", "DriverName": "Generic",
                     "Default": False, "Offline": True, "Status": 7},
                ],
                "hardware": [],
            }
        )
        by_name = {p["device"]: p for p in result["printers"]}
        self.assertEqual(result["default_printer"], "HP LaserJet P1102")
        self.assertEqual(by_name["HP LaserJet P1102"]["connection"], "usb")
        self.assertEqual(by_name["HP LaserJet P1102"]["status"], "ready")
        self.assertTrue(by_name["Microsoft Print to PDF"]["virtual"])
        self.assertFalse(by_name["HP LaserJet P1102"]["virtual"])
        self.assertEqual(by_name["Fila Rede"]["status"], "offline")
        self.assertEqual(by_name["Fila Rede"]["connection"], "network")

    def test_payload_contract_lists_all_and_physical_count_skips_virtual(self):
        result = self.detect(
            {
                "printers": [
                    {"Name": "HP LaserJet P1102", "PortName": "USB001", "DriverName": "HP LaserJet P1102",
                     "Default": True, "Offline": False, "Status": 3},
                    {"Name": "Microsoft Print to PDF", "PortName": "PORTPROMPT:", "DriverName": "Microsoft Print To PDF",
                     "Default": False, "Offline": False, "Status": 3},
                    {"Name": "Fila Rede", "PortName": "IP_10.0.0.5", "DriverName": "Generic",
                     "Default": False, "Offline": True, "Status": 7},
                ],
                "hardware": [],
            }
        )
        required = ("label", "device", "is_default", "status", "connection", "virtual")
        for printer in result["printers"]:
            for key in required:
                self.assertIn(key, printer)
        self.assertEqual(len(result["printers"]), 3)
        self.assertEqual(result["printer_count"], 3)
        self.assertEqual(result["physical_count"], 2)
        self.assertTrue(any(item["virtual"] for item in result["printers"]))
        names = {item["device"] for item in result["printers"]}
        self.assertIn("Microsoft Print to PDF", names)
        self.assertIn("HP LaserJet P1102", names)

    def test_single_item_not_wrapped_in_list_is_accepted(self):
        result = self.detect(
            {"printers": {"Name": "Unica", "PortName": "USB001", "DriverName": "X", "Default": True,
                          "Offline": False, "Status": 3},
             "hardware": []}
        )
        self.assertEqual(len(result["printers"]), 1)

    def test_usb_printer_without_driver_is_reported(self):
        result = self.detect(
            {
                "printers": [],
                "hardware": [
                    {"Name": "Epson L395", "Class": "Printer", "Status": "Error",
                     "InstanceId": "USB\\VID_04B8&PID_1130\\ABC", "Manufacturer": "EPSON"},
                    {"Name": "Canon LiDE 300", "Class": "Image", "Status": "OK",
                     "InstanceId": "USB\\VID_04A9&PID_1", "Manufacturer": "Canon"},
                ],
            }
        )
        self.assertEqual(result["printers"], [])
        kinds = {h["label"]: h["kind"] for h in result["hardware"]}
        self.assertEqual(kinds, {"Epson L395": "printer", "Canon LiDE 300": "scanner"})
        self.assertTrue(any("Epson L395" in w and "driver" in w for w in result["warnings"]))

    def test_usb_printer_with_working_driver_has_no_warning(self):
        result = self.detect(
            {
                "printers": [{"Name": "HP LaserJet P1102", "PortName": "USB001", "DriverName": "HP",
                              "Default": True, "Offline": False, "Status": 3}],
                "hardware": [{"Name": "HP LaserJet P1102", "Class": "Printer", "Status": "OK",
                              "InstanceId": "USBPRINT\\HP", "Manufacturer": "HP"}],
            }
        )
        self.assertEqual(result["warnings"], [])
        self.assertTrue(result["hardware"][0]["has_queue"])

    def test_spooler_down_gives_warning_not_exception(self):
        with patch.object(printing, "_run", return_value=None), patch.object(
            printing, "sys", SimpleNamespace(platform="win32")
        ):
            result = printing.detect_printing()
        self.assertEqual(result["printers"], [])
        self.assertTrue(result["warnings"])

    def test_get_printer_default_flag_is_honored(self):
        """Fallback Get-Printer deve propagar Default=true (antes ficava sempre false)."""
        result = printing._parse_windows_payload(
            {
                "printers": [
                    {
                        "Name": "Brother HL",
                        "PortName": "USB001",
                        "DriverName": "Brother",
                        "Default": True,
                        "Offline": False,
                        "Status": 3,
                        "Source": "get-printer",
                    }
                ],
                "hardware": [],
                "pnp_available": True,
            }
        )
        self.assertEqual(len(result["printers"]), 1)
        self.assertTrue(result["printers"][0]["is_default"])
        self.assertEqual(result["printers"][0]["device"], "Brother HL")

    def test_wmi_shaped_payload_parses_like_cim(self):
        result = printing._parse_windows_payload(
            {
                "printers": [
                    {
                        "Name": "HP DeskJet",
                        "PortName": "USB002",
                        "DriverName": "HP",
                        "Default": False,
                        "Offline": False,
                        "Status": 3,
                        "Source": "wmi",
                    }
                ],
                "hardware": [],
                "pnp_available": True,
            }
        )
        self.assertEqual(result["printers"][0]["connection"], "usb")
        self.assertEqual(result["printers"][0]["status"], "ready")
        self.assertFalse(result["printers"][0]["is_default"])

    def test_pnp_unavailable_warns_but_keeps_queues(self):
        result = printing._parse_windows_payload(
            {
                "printers": [
                    {
                        "Name": "Fila Local",
                        "PortName": "LPT1:",
                        "DriverName": "Generic",
                        "Default": True,
                        "Offline": False,
                        "Status": 3,
                    }
                ],
                "hardware": [],
                "pnp_available": False,
            }
        )
        self.assertEqual(len(result["printers"]), 1)
        self.assertTrue(any("PnP" in w or "PnP" in w or "hardware USB" in w for w in result["warnings"]))
        # detect_printing também agrega physical_count
        with patch.object(printing, "_run", return_value=completed(json.dumps({
            "printers": [
                {"Name": "Fila Local", "PortName": "LPT1:", "DriverName": "Generic",
                 "Default": True, "Offline": False, "Status": 3},
            ],
            "hardware": [],
            "pnp_available": False,
        }))), patch.object(printing, "sys", SimpleNamespace(platform="win32")):
            full = printing.detect_printing()
        self.assertEqual(full["printer_count"], 1)
        self.assertTrue(full["warnings"])


class LinuxDetectionTests(SimpleTestCase):
    LPSTAT_V = (
        "device for Laser_HP: usb://HP/LaserJet%20P1102?serial=123\n"
        "device for Rede_Sala: ipp://10.0.0.9/ipp/print\n"
        "device for PDF: cups-pdf:/\n"
    )
    LPSTAT_P = (
        "printer Laser_HP is idle.  enabled since Thu 30 Oct 2026\n"
        "printer Rede_Sala disabled since Thu 30 Oct 2026 -\n"
        "printer PDF is idle.  enabled since Thu 30 Oct 2026\n"
    )

    def fake_run(self, args, timeout=20):
        if args[:2] == ["lpstat", "-v"]:
            return completed(self.LPSTAT_V)
        if args[:2] == ["lpstat", "-p"]:
            return completed(self.LPSTAT_P)
        if args[:2] == ["lpstat", "-d"]:
            return completed("system default destination: Laser_HP\n")
        return completed("")

    def detect(self, hardware=()):
        with patch.object(printing, "_run", side_effect=self.fake_run), patch.object(
            printing.shutil, "which", return_value="/usr/bin/lpstat"
        ), patch.object(printing, "_linux_usb_hardware", return_value=list(hardware)), patch.object(
            printing, "sys", SimpleNamespace(platform="linux")
        ):
            return printing.detect_printing()

    def test_parses_cups_queues(self):
        result = self.detect()
        by_name = {p["device"]: p for p in result["printers"]}
        self.assertEqual(result["default_printer"], "Laser_HP")
        self.assertEqual(by_name["Laser_HP"]["connection"], "usb")
        self.assertEqual(by_name["Laser_HP"]["status"], "ready")
        self.assertEqual(by_name["Rede_Sala"]["connection"], "network")
        self.assertEqual(by_name["Rede_Sala"]["status"], "offline")
        self.assertTrue(by_name["PDF"]["virtual"])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["printer_count"], 3)
        self.assertEqual(result["physical_count"], 2)

    def test_usb_printer_with_matching_queue_has_no_warning(self):
        hw = {"kind": "printer", "label": "HP LaserJet P1102", "connection": "usb",
              "driver_ok": False, "needs_driver": False, "uri_hint": "LaserJet P1102"}
        result = self.detect([hw])
        self.assertTrue(result["hardware"][0]["has_queue"])
        self.assertEqual(result["warnings"], [])

    def test_usb_printer_without_queue_warns(self):
        hw = {"kind": "printer", "label": "Brother HL-L2350DW", "connection": "usb",
              "driver_ok": False, "needs_driver": False, "uri_hint": "HL-L2350DW"}
        result = self.detect([hw])
        self.assertFalse(result["hardware"][0]["has_queue"])
        self.assertTrue(any("Brother HL-L2350DW" in w for w in result["warnings"]))

    def test_without_cups_but_usb_printer_explains_how_to_install(self):
        hw = {"kind": "printer", "label": "Epson", "connection": "usb", "driver_ok": False,
              "needs_driver": False, "uri_hint": ""}
        with patch.object(printing.shutil, "which", return_value=None), patch.object(
            printing, "_linux_usb_hardware", return_value=[hw]
        ), patch.object(printing, "sys", SimpleNamespace(platform="linux")):
            result = printing.detect_printing()
        self.assertEqual(result["printers"], [])
        self.assertTrue(any("cups" in w.lower() for w in result["warnings"]))

    def test_sysfs_usb_scan_finds_printer_class(self):
        # Nomes de pasta com ":" nao existem no Windows: simula o sysfs em memoria.
        files = {
            "1-2:1.0/bInterfaceClass": "07",
            "1-2/manufacturer": "HP",
            "1-2/product": "LaserJet P1102",
            "1-2/idVendor": "03f0",
            "1-2/idProduct": "002a",
            "1-3:1.0/bInterfaceClass": "03",  # HID, ignorado
        }

        def fake_read(path):
            key = "/".join(path.parts[-2:])
            return files.get(key, "")

        names = ["1-2", "1-2:1.0", "1-3:1.0", "usb1"]
        fake_entries = [Path("/sys/bus/usb/devices") / name for name in names]
        with patch.object(printing, "_read_text", side_effect=fake_read), patch.object(
            Path, "iterdir", return_value=iter(fake_entries)
        ):
            found = printing._linux_usb_hardware()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["kind"], "printer")
        self.assertEqual(found[0]["label"], "HP LaserJet P1102")


class ListPrintersCompatTests(SimpleTestCase):
    def test_list_printers_returns_queue_list_and_usb_filter(self):
        data = {
            "printers": [
                {"device": "A", "connection": "usb"},
                {"device": "B", "connection": "network"},
            ],
            "default_printer": "",
            "hardware": [],
            "warnings": [],
            "platform": "linux",
        }
        with patch.object(printing, "detect_printing", return_value=data):
            self.assertEqual(len(printing.list_printers()), 2)
            self.assertEqual([p["device"] for p in printing.list_printers(local_usb_only=True)], ["A"])
