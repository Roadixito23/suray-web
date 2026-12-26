// Comportamiento comun del panel /edit/: ventanas (<dialog>), confirmacion al eliminar y menu.
(function () {
  'use strict';

  function cerrar(dlg) {
    // Al editar un aviso la ventana tiene su propia URL: cerrarla vuelve a la lista.
    if (dlg.dataset.volver) { window.location.href = dlg.dataset.volver; } else { dlg.close(); }
  }

  document.addEventListener('click', function (e) {
    var abre = e.target.closest('[data-abrir]');
    if (abre) { document.getElementById(abre.dataset.abrir).showModal(); return; }
    var cierra = e.target.closest('[data-cerrar]');
    if (cierra) { cerrar(cierra.closest('dialog')); return; }
    document.querySelectorAll('.menu[open]').forEach(function (m) {
      if (!m.contains(e.target)) { m.open = false; }
    });
  });

  document.querySelectorAll('dialog').forEach(function (dlg) {
    dlg.addEventListener('cancel', function (e) {
      if (e.target === dlg && dlg.dataset.volver) { e.preventDefault(); cerrar(dlg); }
    });
    if (dlg.hasAttribute('data-abierto')) { dlg.showModal(); }
  });

  // <form data-confirmar="¿Eliminar...?">: pide confirmacion antes de enviar.
  var confirmar = document.getElementById('dlg-confirmar');
  var pendiente = null;
  document.addEventListener('submit', function (e) {
    var texto = e.target.dataset.confirmar;
    if (!texto) { return; }
    e.preventDefault();
    pendiente = e.target;
    document.getElementById('dlg-confirmar-texto').textContent = texto;
    confirmar.showModal();
  });
  confirmar.querySelector('[data-aceptar]').addEventListener('click', function () {
    if (pendiente) { pendiente.submit(); }  // submit() no vuelve a disparar el evento
  });
})();
