from collections import Counter

from django.core.management.base import BaseCommand

from core.digitalization import list_scanners
from core.integration_service import get_scanimage_bin
from core.scanner_backends import get_active_scanner_backend, scanner_capabilities


class Command(BaseCommand):
    help = "Lista scanners visiveis ao backend ativo (SANE ou NAPS2)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--verbose",
            action="store_true",
            help="Mostra backend ativo e caminhos de configuracao.",
        )
        parser.add_argument(
            "--deep",
            action="store_true",
            help="Busca profunda na rede (eSCL mDNS prolongado e sonda de hosts/sub-rede).",
        )

    def handle(self, *args, **options):
        verbose = options["verbose"]
        deep = options["deep"]
        if verbose:
            caps = scanner_capabilities()
            backend = get_active_scanner_backend()
            self.stdout.write("backend: %s" % caps.get("backend"))
            self.stdout.write("platform: %s" % caps.get("platform"))
            self.stdout.write("scanimage: %s" % get_scanimage_bin())
            if caps.get("naps2_drivers"):
                self.stdout.write("NAPS2 drivers: %s" % ", ".join(caps["naps2_drivers"]))
            if caps.get("network_discovery"):
                self.stdout.write(
                    "network_discovery: %s" % ", ".join(caps["network_discovery"])
                )
            naps2 = getattr(backend, "console_path", None)
            if naps2:
                self.stdout.write("NAPS2.Console: %s" % naps2)
        try:
            scan_result = list_scanners(deep_network=deep)
        except RuntimeError as error:
            self.stderr.write(str(error))
            return
        devices = scan_result.devices
        if verbose and scan_result.discovery:
            self.stdout.write("discovery:")
            for entry in scan_result.discovery:
                self.stdout.write(
                    "  %s: count=%s status=%s %sms"
                    % (
                        entry.get("step"),
                        entry.get("count"),
                        entry.get("status"),
                        entry.get("duration_ms"),
                    )
                )
        if scan_result.warnings:
            for warning in scan_result.warnings:
                self.stderr.write("aviso: %s" % warning)
        if verbose:
            self.stdout.write(
                "network_device_count: %s" % scan_result.network_device_count
            )
        if not devices:
            self.stdout.write("Nenhum scanner detectado.")
            return
        if verbose:
            by_driver = Counter(
                (item.get("driver") or item.get("interface") or "?")
                for item in devices
            )
            for driver, count in sorted(by_driver.items()):
                self.stdout.write("count[%s]: %s" % (driver, count))
        for device in devices:
            source = device.get("source", "")
            suffix = " [%s]" % source if source else ""
            self.stdout.write(
                "%s\t%s%s" % (device["device"], device["description"], suffix)
            )
