from django.contrib import admin

from .models import Caixa, Guia, Lote, LoteDeGuia, ScanDocument, Status

admin.site.register([Caixa, Lote, Guia, LoteDeGuia, ScanDocument, Status])
