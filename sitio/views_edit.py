from datetime import datetime
from functools import wraps

from django.contrib import messages
from django.contrib.auth.views import LoginView, LogoutView
from django.core.cache import cache
from django.contrib.auth import update_session_auth_hash
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Max
from django.utils.html import format_html
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.urls import reverse, reverse_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from . import vivo
from .forms import CuentaForm, EditAuthenticationForm, AvisoForm, FeriadoForm, HorarioOficinaFormSet, OficinaForm, SinRecorridoForm
from .models import Aviso, Feriado, Horario, Oficina, Ruta, SinRecorrido

MAX_INTENTOS = 5
BLOQUEO_SEGUNDOS = 15 * 60

TIPOS = {
    "lv": Horario.TipoDia.LUNES_VIERNES,
    "sab": Horario.TipoDia.SABADO,
    "df": Horario.TipoDia.DOMINGO_FERIADO,
}


def no_indexable(view):
    """Cabeceras para que buscadores y caches no guarden nada de /edit/."""

    @wraps(view)
    def envuelta(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        return response

    return never_cache(envuelta)


def solo_staff(view):
    @wraps(view)
    def envuelta(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f"{reverse('sitio:edit_login')}?next={request.path}")
        if not (request.user.is_active and request.user.is_staff):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return envuelta


def _clave_intentos(request, username):
    ip = request.META.get("REMOTE_ADDR", "")
    return f"edit-login:{ip}:{(username or '').strip().lower()}"


class EditLoginView(LoginView):
    template_name = "edit/login.html"
    authentication_form = EditAuthenticationForm
    redirect_authenticated_user = True
    next_page = reverse_lazy("sitio:edit_inicio")

    def post(self, request, *args, **kwargs):
        clave = _clave_intentos(request, request.POST.get("username"))
        if cache.get(clave, 0) >= MAX_INTENTOS:
            form = self.get_form()
            form.is_valid()
            form.add_error(None, "Demasiados intentos. Espera 15 minutos e inténtalo de nuevo.")
            response = self.render_to_response(self.get_context_data(form=form))
            response.status_code = 429
            return response
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        clave = _clave_intentos(self.request, self.request.POST.get("username"))
        cache.add(clave, 0, BLOQUEO_SEGUNDOS)
        cache.incr(clave)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(_clave_intentos(self.request, self.request.POST.get("username")))
        return super().form_valid(form)


edit_login = no_indexable(EditLoginView.as_view())
edit_logout = no_indexable(LogoutView.as_view(next_page=reverse_lazy("sitio:edit_login")))


@no_indexable
@solo_staff
def edit_inicio(request):
    return redirect("sitio:edit_horarios", tipo="lv")


def _filas_desde_bd(ruta, tipo_dia):
    horas = Horario.objects.filter(ruta=ruta, tipo_dia=tipo_dia).order_by("hora_salida")
    return [{"valor": h.hora_salida.strftime("%H:%M"), "error": ""} for h in horas]


def _bloques(tipo_dia, post=None):
    """Una entrada por ciudad de origen, con sus filas (de la BD o del POST)."""
    bloques = []
    hay_errores = False
    for ruta in Ruta.objects.order_by("id"):
        if post is None:
            filas = _filas_desde_bd(ruta, tipo_dia)
        else:
            filas = []
            vistos = set()
            for crudo in post.getlist(f"horas_{ruta.id}"):
                valor = crudo.strip()
                if not valor:
                    continue
                fila = {"valor": valor, "error": ""}
                try:
                    hora = datetime.strptime(valor, "%H:%M").time()
                except ValueError:
                    fila["error"] = "Usa el formato HH:MM, por ejemplo 07:30."
                    hay_errores = True
                else:
                    if hora in vistos:
                        continue
                    vistos.add(hora)
                    fila["valor"] = hora.strftime("%H:%M")
                    fila["hora"] = hora
                filas.append(fila)
        bloques.append({"ruta": ruta, "filas": filas})
    return bloques, hay_errores


def _aviso_publicado(texto):
    """Mensaje de guardado con enlaces para comprobar el cambio en el sitio publico."""
    return format_html(
        '{} Los visitantes lo ven en unos 15 s: ver '
        '<a href="{}" target="_blank" rel="noopener">Inicio</a> o '
        '<a href="{}" target="_blank" rel="noopener">Horarios</a>.',
        texto, reverse("sitio:inicio"), reverse("sitio:horarios"),
    )


@no_indexable
@solo_staff
@require_http_methods(["GET", "POST"])
def edit_horarios(request, tipo):
    if tipo not in TIPOS:
        raise Http404
    tipo_dia = TIPOS[tipo]

    if request.method == "POST":
        bloques, hay_errores = _bloques(tipo_dia, request.POST)
        especial = request.POST.get("especial") == "on"
        if not hay_errores:
            with transaction.atomic():
                for bloque in bloques:
                    nuevas = {f["hora"] for f in bloque["filas"]}
                    existentes = Horario.objects.filter(ruta=bloque["ruta"], tipo_dia=tipo_dia)
                    existentes.exclude(hora_salida__in=nuevas).delete()
                    ya_estan = set(existentes.values_list("hora_salida", flat=True))
                    Horario.objects.bulk_create([
                        Horario(ruta=bloque["ruta"], tipo_dia=tipo_dia, hora_salida=hora)
                        for hora in sorted(nuevas - ya_estan)
                    ])
                Horario.objects.filter(tipo_dia=tipo_dia).update(es_horario_especial=especial)
            vivo.invalidar()  # bulk_create y update() no disparan señales
            messages.success(request, _aviso_publicado("Horarios guardados."))
            return HttpResponseRedirect(reverse("sitio:edit_horarios", args=[tipo]))
        messages.error(request, "Revisa las horas marcadas. No se guardó nada.")
    else:
        bloques, _ = _bloques(tipo_dia)
        especial = Horario.objects.filter(tipo_dia=tipo_dia, es_horario_especial=True).exists()

    return render(request, "edit/horarios.html", {
        "tipo": tipo,
        "tabs": [(slug, Horario.TipoDia(valor).label) for slug, valor in TIPOS.items()],
        "bloques": bloques,
        "especial": especial,
    })


def _tarjeta_oficina(oficina, post=None):
    return {
        "oficina": oficina,
        "form": OficinaForm(post, instance=oficina, prefix=f"of{oficina.pk}"),
        "horarios": HorarioOficinaFormSet(post, instance=oficina, prefix=f"h{oficina.pk}"),
    }


@no_indexable
@solo_staff
@require_http_methods(["GET", "POST"])
def edit_oficinas(request, pk=None):
    if request.method == "POST" and pk is None:
        raise Http404
    tarjetas = []
    for oficina in Oficina.objects.order_by("ciudad", "orden"):
        if request.method == "POST" and oficina.pk == pk:
            tarjeta = _tarjeta_oficina(oficina, request.POST)
            if tarjeta["form"].is_valid() and tarjeta["horarios"].is_valid():
                with transaction.atomic():
                    tarjeta["form"].save()
                    formset = tarjeta["horarios"]
                    nuevos = formset.save(commit=False)
                    for obj in formset.deleted_objects:
                        obj.delete()
                    siguiente = (oficina.horarios.aggregate(m=Max("orden"))["m"] or 0) + 1
                    for obj in nuevos:
                        if obj.pk is None:
                            obj.orden = siguiente
                            siguiente += 1
                        obj.save()
                messages.success(request, f"Guardado: {oficina}.")
                return HttpResponseRedirect(f"{reverse('sitio:edit_oficinas')}#oficina-{oficina.pk}")
            messages.error(request, f"Revisa los campos marcados de {oficina}. No se guardó nada.")
        else:
            tarjeta = _tarjeta_oficina(oficina)
        tarjetas.append(tarjeta)
    return render(request, "edit/oficinas.html", {"tarjetas": tarjetas})


def _render_dias(request, form_feriado=None, form_sin=None):
    """Feriados y dias sin recorrido en una sola lista. Un formulario con errores reabre su ventana."""
    hoy = timezone.localdate()
    dias = [{
        "titulo": f.nombre, "fechas": f"{f.fecha:%d-%m-%Y}", "desde": f.fecha, "hasta": f.fecha,
        "nota": "Feriado sin recorrido" if f.sin_servicio else "Feriado, horario de domingo",
        "sin": f.sin_servicio, "campo": "feriado", "pk": f.pk, "url": reverse("sitio:edit_feriados"),
    } for f in Feriado.objects.all()]
    dias += [{
        "titulo": "Sin recorrido", "fechas": str(d), "desde": d.desde, "hasta": d.hasta, "nota": d.motivo,
        "sin": True, "campo": "dia", "pk": d.pk, "url": reverse("sitio:edit_sin_recorrido"),
    } for d in SinRecorrido.objects.all()]
    dias.sort(key=lambda d: d["desde"])
    de_hoy = [d for d in dias if d["desde"] <= hoy <= d["hasta"]]
    detalle = " · ".join(f"{d['titulo']}: {d['nota']}" if d["nota"] else d["titulo"] for d in de_hoy)
    return render(request, "edit/dias.html", {
        "proximos": [d for d in dias if d["hasta"] >= hoy],
        "pasados": [d for d in reversed(dias) if d["hasta"] < hoy],
        "hoy_sin": any(d["sin"] for d in de_hoy),
        "hoy_detalle": detalle or "La portada muestra las salidas normales.",
        "form_feriado": form_feriado or FeriadoForm(),
        "form_sin": form_sin or SinRecorridoForm(initial={"desde": hoy}),
        "abrir": "feriado" if form_feriado else "sin" if form_sin else "",
    })


@no_indexable
@solo_staff
@require_http_methods(["GET"])
def edit_dias(request):
    return _render_dias(request)


@no_indexable
@solo_staff
@require_http_methods(["GET", "POST"])
def edit_feriados(request):
    if request.method == "GET":
        return redirect("sitio:edit_dias")
    if request.POST.get("accion") == "eliminar":
        feriado = get_object_or_404(Feriado, pk=request.POST.get("feriado"))
        feriado.delete()
        vivo.invalidar()
        messages.success(request, _aviso_publicado(f"Feriado eliminado: {feriado.nombre}."))
        return redirect("sitio:edit_dias")
    form = FeriadoForm(request.POST)
    if form.is_valid():
        form.save()
        vivo.invalidar()
        messages.success(request, _aviso_publicado("Feriado agregado."))
        return redirect("sitio:edit_dias")
    return _render_dias(request, form_feriado=form)


@no_indexable
@solo_staff
@require_http_methods(["GET", "POST"])
def edit_sin_recorrido(request):
    if request.method == "GET":
        return redirect("sitio:edit_dias")
    if request.POST.get("accion") == "eliminar":
        dia = get_object_or_404(SinRecorrido, pk=request.POST.get("dia"))
        dia.delete()
        vivo.invalidar()
        messages.success(request, f"Aviso de sin recorrido eliminado: {dia}.")
        return redirect("sitio:edit_dias")
    form = SinRecorridoForm(request.POST)
    if form.is_valid():
        dia = form.save()
        vivo.invalidar()
        if dia.desde <= timezone.localdate() <= dia.hasta:
            cuando = "Los visitantes lo ven en unos 15 s"
        else:
            cuando = "El cartel aparece solo en esas fechas"
        messages.success(request, format_html(
            'Sin recorrido guardado: {}. {}: ver <a href="{}" target="_blank" rel="noopener">Inicio</a>.',
            dia, cuando, reverse("sitio:inicio"),
        ))
        return redirect("sitio:edit_dias")
    return _render_dias(request, form_sin=form)


@no_indexable
@solo_staff
@require_http_methods(["GET", "POST"])
def edit_avisos(request, pk=None):
    aviso = get_object_or_404(Aviso, pk=pk) if pk else None
    form = AvisoForm(instance=aviso)
    if request.method == "POST":
        if request.POST.get("accion") == "eliminar":
            borrado = get_object_or_404(Aviso, pk=request.POST.get("aviso"))
            borrado.delete()
            vivo.invalidar()
            messages.success(request, _aviso_publicado(f"Aviso eliminado: {borrado.titulo}."))
            return redirect("sitio:edit_avisos")
        form = AvisoForm(request.POST, instance=aviso)
        if form.is_valid():
            form.save()
            vivo.invalidar()
            messages.success(request, _aviso_publicado("Aviso guardado."))
            return redirect("sitio:edit_avisos")
        messages.error(request, "Revisa los campos marcados. No se guardó nada.")
    hoy = timezone.localdate()
    vigentes, otros = [], []
    for a in Aviso.objects.all():
        en_fecha = (not a.desde or a.desde <= hoy) and (not a.hasta or a.hasta >= hoy)
        (vigentes if a.activo and en_fecha else otros).append(a)
    return render(request, "edit/avisos.html", {
        "form": form, "editando": aviso, "vigentes": vigentes, "otros": otros,
    })


@no_indexable
@solo_staff
@require_http_methods(["GET", "POST"])
def edit_cuenta(request):
    if request.method == "POST":
        form = CuentaForm(request.user, request.POST)
        if form.is_valid():
            user = form.save()
            update_session_auth_hash(request, user)
            messages.success(request, "Cuenta actualizada.")
            return redirect("sitio:edit_cuenta")
        messages.error(request, "Revisa los campos marcados. No se guardó nada.")
    else:
        form = CuentaForm(request.user)
    return render(request, "edit/cuenta.html", {"form": form})
