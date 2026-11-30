"""Filtros de la pagina de Horarios (diseño copiado de suray-horario-generator)."""
import re
import unicodedata

from django import template
from django.utils.html import conditional_escape
from django.utils.safestring import mark_safe

register = template.Library()

AGUDO = "\u0301"
# Diacriticos que se quitan (todos menos el agudo): diéresis, virgulilla, etc.
OTRAS_MARCAS = re.compile("[\u0300\u0302-\u036f]")
VOCAL_CON_TILDE = re.compile("([aeiouAEIOU])" + AGUDO)


@register.filter
def tildes(texto):
    """La fuente Rainbow After Rains no dibuja tildes: la vocal va sola y el CSS
    (.hc-tilde::after) le pone un apostrofo encima, igual que renderAccents del generador."""
    texto = OTRAS_MARCAS.sub("", unicodedata.normalize("NFD", str(texto)))
    partes = VOCAL_CON_TILDE.split(texto)
    # split con grupo: [texto, vocal, texto, vocal, ..., texto]
    salida = []
    for i, parte in enumerate(partes):
        parte = conditional_escape(parte.replace(AGUDO, ""))
        salida.append(f'<span class="hc-tilde">{parte}</span>' if i % 2 else parte)
    return mark_safe("".join(salida))
