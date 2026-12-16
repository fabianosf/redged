import io
import time
from unittest.mock import patch

import pypdfium2 as pdfium
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from .guide_files import GuideFile, GuideFileNotFound
from .models import Guia, GuiaLegado


def make_pdf(pages=1) -> bytes:
    document = pdfium.PdfDocument.new()
    for _ in range(pages):
        document.new_page(200, 200)
    buffer = io.BytesIO()
    document.save(buffer)
    document.close()
    return buffer.getvalue()


PDF = make_pdf(1)


def fake_load(guide, local_document=None):
    if guide.arquivo.startswith("sumiu"):
        raise GuideFileNotFound("Arquivo %s nao encontrado." % guide.arquivo)
    return GuideFile(PDF, "application/pdf", "wasabi")


def fake_load_legado(guide):
    return fake_load(guide)


class GuiaOrdemTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_superuser("ordem.admin", "o@x.com", "x"))
        Guia.objects.create(guia="1", data_guia="2026-11-01", carro="A1")
        Guia.objects.create(guia="2", data_guia="2026-11-20", carro="A1")
        Guia.objects.create(guia="3", data_guia="2026-11-10", carro="A1")
        Guia.objects.create(guia="4", data_guia=None, carro="A1")
        GuiaLegado.objects.create(guia="5", data_viagem="2026-11-15", carro="A1")

    def codes(self, query=""):
        response = self.client.get("/api/guias/buscar/?carro=A1" + query)
        self.assertEqual(response.status_code, 200)
        return [item["guia"] for item in response.data["results"]]

    def test_default_is_most_recent_first_and_undated_last(self):
        self.assertEqual(self.codes(), ["2", "5", "3", "1", "4"])
        self.assertEqual(self.codes("&ordem=recentes"), ["2", "5", "3", "1", "4"])

    def test_oldest_first_keeps_undated_last(self):
        self.assertEqual(self.codes("&ordem=antigas"), ["1", "3", "5", "2", "4"])

    def test_invalid_order_is_rejected(self):
        self.assertEqual(self.client.get("/api/guias/buscar/?carro=A1&ordem=x").status_code, 400)


@patch("core.guide_files._load", side_effect=fake_load)
@patch("core.guide_files.load_guia_legado_file", side_effect=fake_load_legado)
class BaixarMatriculaTests(TestCase):
    URL = "/api/guias/baixar-matricula/"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_superuser("zip.admin", "z@x.com", "x"))
        Guia.objects.create(guia="10", arquivo="a.pdf", data_guia="2026-11-01", matricula_motorista="076521", nome_motorista="JOSE SILVA")
        Guia.objects.create(guia="11", arquivo="b.pdf", data_guia="2025-01-05", matricula_motorista="76521", nome_motorista="JOSE SILVA")
        Guia.objects.create(guia="12", arquivo="sumiu.pdf", data_guia="2024-01-05", matricula_motorista="76521")
        Guia.objects.create(guia="13", arquivo="", data_guia="2024-01-06", matricula_motorista="76521")
        Guia.objects.create(guia="14", arquivo="c.pdf", matricula_motorista="765210", nome_motorista="OUTRO")
        GuiaLegado.objects.create(guia="10", arquivo="legado/10.pdf", data_viagem="2019-02-01", matricula_motorista="76521")
        GuiaLegado.objects.create(guia="20", arquivo="legado/20.pdf", data_viagem="2019-03-01", matricula_motorista="76521")

    def _wait_ready(self, job_id, timeout=20):
        deadline = time.time() + timeout
        while time.time() < deadline:
            response = self.client.get(self.URL + "?job=%s" % job_id)
            self.assertEqual(response.status_code, 200)
            data = response.json()
            if data["status"] in ("ready", "error"):
                return data
            time.sleep(0.05)
        self.fail("job nao ficou pronto a tempo")

    def test_requires_matricula_or_name(self, *_):
        self.assertEqual(self.client.get(self.URL).status_code, 400)
        self.assertEqual(self.client.get(self.URL + "?motorista=jo").status_code, 400)

    def test_count_is_exact_matricula_with_variants_and_without_duplicates(self, *_):
        data = self.client.get(self.URL + "?matricula=76521&contar=1").json()
        self.assertEqual(data["total"], 4)
        self.assertFalse(data["truncado"])
        self.assertEqual(data["matriculas"], 1)
        self.assertEqual(self.client.get(self.URL + "?matricula=076521&contar=1").json()["total"], 4)

    def test_async_pdf_job_merges_and_skips_missing(self, *_):
        start = self.client.get(self.URL + "?matricula=76521&iniciar=1")
        self.assertEqual(start.status_code, 202)
        job_id = start.json()["job_id"]
        self.assertTrue(job_id)
        status = self._wait_ready(job_id)
        self.assertEqual(status["status"], "ready")
        self.assertEqual(status["included"], 3)
        self.assertEqual(status["skipped"], 1)

        response = self.client.get(self.URL + "?job=%s&download=1" % job_id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("guias-76521.pdf", response["Content-Disposition"])
        self.assertEqual(response["X-RedGED-Incluidas"], "3")
        self.assertEqual(response["X-RedGED-Ignoradas"], "1")
        merged = pdfium.PdfDocument(b"".join(response.streaming_content))
        self.assertEqual(len(merged), 3)
        merged.close()

    def test_search_by_name_reports_distinct_matriculas(self, *_):
        data = self.client.get(self.URL + "?motorista=jose&contar=1").json()
        self.assertEqual(data["total"], 2)

    def test_limit_keeps_most_recent_and_flags_truncation(self, *_):
        with patch("core.views.MAX_PDF_DOWNLOAD_GUIDES", 2), patch("core.guide_files.MAX_PDF_DOWNLOAD_GUIDES", 2):
            data = self.client.get(self.URL + "?matricula=76521&contar=1").json()
            self.assertEqual((data["total"], data["truncado"], data["limite"]), (2, True, 2))
            start = self.client.get(self.URL + "?matricula=76521&iniciar=1")
            self.assertEqual(start.status_code, 202)
            status = self._wait_ready(start.json()["job_id"])
        self.assertEqual(status["status"], "ready")
        self.assertTrue(status["truncado"])
        self.assertEqual(status["included"], 2)

    def test_no_results_returns_404(self, *_):
        self.assertEqual(self.client.get(self.URL + "?matricula=999999&iniciar=1").status_code, 404)

    def test_user_without_access_is_blocked(self, *_):
        outsider = APIClient()
        outsider.force_authenticate(get_user_model().objects.create_user("fora.zip", "f@x.com", "x"))
        self.assertIn(outsider.get(self.URL + "?matricula=76521&iniciar=1").status_code, (403, 404))
