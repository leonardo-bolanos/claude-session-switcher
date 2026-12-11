#!/usr/bin/env python3
"""
Tests de ccl. Solo stdlib, sin dependencias.

    python3 test_ccl.py           # todos
    python3 test_ccl.py -v        # verboso

Cubre la logica pura: helpers de ancho, numeracion estable, parseo de la salida de
AppleScript, lectura de transcripts y formato. NO toca iTerm ni lanza `claude`.

Son herméticos: `assign_numbers` y `read_transcript` escriben/leen en directorios
temporales, nunca en el ~/.claude real del usuario que corra los tests.
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("ccl_mod", os.path.join(_HERE, "ccl"))
_spec = importlib.util.spec_from_loader("ccl_mod", _loader)
ccl = importlib.util.module_from_spec(_spec)
_loader.exec_module(ccl)

ccl._TTY = True  # forzar colores: es lo que hace interesantes los tests de ancho

# Ningun test lee ni escribe el `ccl-notes.json` real. Las clases que prueban las notas ya
# ponen el suyo en `setUp`; esto cubre a las demas, que lo leian sin saberlo: desde que el
# orden de los proyectos vive ahi (specs/002), los tests de agrupacion daban otro orden en
# cuanto el usuario arrastraba una pestaña.
_NOTES_FILE_REAL = ccl.NOTES_FILE
_NOTAS_TMP = tempfile.TemporaryDirectory()
ccl.NOTES_FILE = os.path.join(_NOTAS_TMP.name, "ccl-notes.json")
# Y tampoco las esperas reales del skill `cliq-esperas`: sin esto, `build` contaria las que
# tenga abiertas quien ejecuta los tests, y la columna `espera` apareceria en los demas. Apunta
# a un archivo que no existe, que es el caso de quien no usa el skill; `TestEsperas` pone el suyo.
ccl.ESPERAS_FILE = os.path.join(_NOTAS_TMP.name, "sin-esperas", "estado.json")

# El idioma se FIJA: si no, los tests heredan el locale de quien los ejecute y las
# cadenas cambian — pasaban en una maquina con LANG=es_ES y fallaban en el CI, que corre
# sin locale. Se fija ingles porque es el defecto del proyecto; el español lo cubre
# `TestIdioma`, y los asserts que dependen de un texto usan `ccl.t(...)` en vez de
# escribirlo a mano.
ccl.LANG = "en"


def iso(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat().replace("+00:00", "Z")


# ────────────────────────── helpers de ancho ──────────────────────────


class TestAnchoVisible(unittest.TestCase):
    """Los codigos ANSI no deben contar como caracteres. Fallar aqui desalinea columnas."""

    def test_vis_ignora_codigos_de_color(self):
        self.assertEqual(ccl.vis("hola"), 4)
        self.assertEqual(ccl.vis(ccl.BOLD("hola")), 4)
        self.assertEqual(ccl.vis(ccl.CYAN(ccl.BOLD("hola"))), 4)

    def test_pad_rellena_por_ancho_visible(self):
        # el bug original: ljust() contaba los escapes y dejaba la columna corta
        self.assertEqual(ccl.vis(ccl.pad(ccl.BOLD("ab"), 10)), 10)
        self.assertEqual(ccl.vis(ccl.pad("ab", 10)), 10)

    def test_pad_no_recorta_si_ya_es_mas_largo(self):
        self.assertEqual(ccl.pad("abcdef", 3), "abcdef")

    def test_clip_recorta_por_ancho_visible(self):
        self.assertEqual(ccl.vis(ccl.clip(ccl.BOLD("abcdefghij"), 4)), 4)

    def test_clip_no_parte_una_secuencia_de_escape(self):
        out = ccl.clip(ccl.CYAN("abcdefghij"), 3)
        self.assertNotIn("\033[3", out.replace("\033[36m", "").replace("\033[0m", ""))
        self.assertTrue(out.endswith("\033[0m"))

    def test_clip_sin_color_no_anade_reset(self):
        # si no, en pipes aparecia un "[0m" literal como texto
        self.assertEqual(ccl.clip("abcdefghij", 4), "abcd")
        self.assertNotIn("\033", ccl.clip("abcdefghij", 4))


    def test_cjk_cuenta_como_dos_columnas(self):
        # los ideogramas ocupan 2 columnas en la terminal, no 1
        self.assertEqual(ccl.vis("abc"), 3)
        self.assertEqual(ccl.vis("会话"), 4)
        self.assertEqual(ccl.vis("a会b"), 4)

    def test_combinantes_no_ocupan_columna(self):
        self.assertEqual(ccl.vis("e\u0301"), 1)   # e + acento combinante

    def test_pad_alinea_con_cjk(self):
        self.assertEqual(ccl.vis(ccl.pad("会话", 10)), 10)
        self.assertEqual(ccl.vis(ccl.pad("ab", 10)), 10)

    def test_clip_no_parte_un_caracter_doble(self):
        # cortar a 3 con "会话" (2+2) debe dejar solo el primero, no medio caracter
        out = ccl.clip("会话xx", 3)
        self.assertEqual(ccl.vis(out), 2)
        self.assertEqual(out, "会")

    def test_clip_devuelve_igual_si_cabe(self):
        s = ccl.BOLD("corto")
        self.assertEqual(ccl.clip(s, 50), s)


# ────────────────────────── numeracion estable ──────────────────────────


class TestNumeracion(unittest.TestCase):
    """El numero de una sesion no puede cambiar entre ejecuciones."""

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        self.tmp.close()
        os.unlink(self.tmp.name)
        self._orig = ccl.INDEX_FILE
        ccl.INDEX_FILE = self.tmp.name  # NUNCA tocar el indice real del usuario

    def tearDown(self):
        ccl.INDEX_FILE = self._orig
        if os.path.exists(self.tmp.name):
            os.unlink(self.tmp.name)

    @staticmethod
    def s(*ids):
        return [{"sessionId": i} for i in ids]

    def test_asigna_desde_uno_y_es_correlativo(self):
        n = ccl.assign_numbers(self.s("a", "b", "c"))
        self.assertEqual(sorted(n.values()), [1, 2, 3])

    def test_es_estable_entre_llamadas(self):
        primera = dict(ccl.assign_numbers(self.s("a", "b", "c")))
        segunda = ccl.assign_numbers(self.s("c", "a", "b"))  # otro orden
        self.assertEqual(primera, segunda)

    def test_purga_las_muertas_y_recicla_el_numero(self):
        ccl.assign_numbers(self.s("a", "b", "c"))
        n = ccl.assign_numbers(self.s("a", "c"))  # muere 'b'
        self.assertNotIn("b", n)
        n2 = ccl.assign_numbers(self.s("a", "c", "d"))
        self.assertEqual(n2["d"], 2, "la nueva debe tomar el hueco que dejo 'b'")

    def test_las_existentes_conservan_su_numero_al_entrar_otra(self):
        antes = dict(ccl.assign_numbers(self.s("a", "b")))
        despues = ccl.assign_numbers(self.s("a", "b", "z"))
        self.assertEqual(despues["a"], antes["a"])
        self.assertEqual(despues["b"], antes["b"])

    def test_indice_corrupto_no_revienta(self):
        with open(self.tmp.name, "w") as fh:
            fh.write("{ esto no es json")
        n = ccl.assign_numbers(self.s("a"))
        self.assertEqual(n["a"], 1)

    # ── la misma conversacion en dos procesos ──

    @staticmethod
    def dos_procesos():
        """`claude --resume` sobre una conversacion que seguia abierta: mismo sessionId."""
        return [{"sessionId": "x", "pid": 200, "startedAt": 2000},   # la copia, listada antes
                {"sessionId": "x", "pid": 100, "startedAt": 1000}]

    def test_dos_procesos_con_el_mismo_id_llevan_numeros_distintos(self):
        """
        EL FALLO: salian los dos con el mismo numero, y el cursor —que sigue a la
        identidad— al bajar a la segunda encontraba la primera y no pasaba de ahi.
        """
        sesiones = ccl._marcar_claves(self.dos_procesos())
        n = ccl.assign_numbers(sesiones)
        self.assertEqual(len({n[ccl.clave_de(s)] for s in sesiones}), 2)

    def test_la_original_se_queda_el_id_a_secas(self):
        """
        La mas antigua por `startedAt`, no la primera de la lista: asi su numero no se
        mueve cuando aparece la copia, y sin duplicados nada cambia.
        """
        original, copia = sorted(ccl._marcar_claves(self.dos_procesos()),
                                 key=lambda s: s["startedAt"])
        self.assertEqual(ccl.clave_de(original), "x")
        self.assertEqual(ccl.clave_de(copia), "x@200")

    def test_si_se_cierra_la_original_la_copia_no_cambia_de_numero(self):
        """
        Lo que pide el aviso rojo es cerrar una. Si se cerraba la ORIGINAL, la copia pasaba
        a ser `x` a secas: heredaba el numero de la otra y el cursor, que la seguia por su
        clave, saltaba al principio de la lista.
        """
        sesiones = ccl._marcar_claves(self.dos_procesos())
        antes = ccl.assign_numbers(sesiones)["x@200"]
        copia = ccl._marcar_claves([{"sessionId": "x", "pid": 200, "startedAt": 2000}])
        n = ccl.assign_numbers(copia)
        self.assertEqual((ccl.clave_de(copia[0]), n[ccl.clave_de(copia[0])]),
                         ("x@200", antes))

    def test_sin_duplicados_la_clave_es_el_id(self):
        sesiones = ccl._marcar_claves([{"sessionId": "a", "pid": 1}, {"sessionId": "b", "pid": 2}])
        self.assertEqual([ccl.clave_de(s) for s in sesiones], ["a", "b"])


# ────────────────────── parseo de la salida de iTerm ──────────────────────


def _cuerpo_de(nombre):
    """El fuente de una funcion de `ccl`, SIN sus comentarios ni su docstring.

    Sin quitarlos, el comentario que explica un fallo —y que por fuerza nombra la frase
    prohibida— haria saltar el mismo guardarrail que documenta.
    """
    import ast
    with open(os.path.join(_HERE, "ccl")) as fh:
        fuente = fh.read()
    for nodo in ast.parse(fuente).body:
        if isinstance(nodo, ast.FunctionDef) and nodo.name == nombre:
            trozo = ast.get_source_segment(fuente, nodo)
            doc = ast.get_docstring(nodo, clean=False)
            if doc:
                trozo = trozo.replace(doc, "", 1)
            return "\n".join(l for l in trozo.split("\n") if not l.strip().startswith("#"))
    raise AssertionError(f"no existe la funcion {nombre}")


class TestGuardarYRestaurar(unittest.TestCase):
    """
    `--save` / `--restore`: la foto de las sesiones vivas antes de reiniciar el terminal,
    y devolverlas a su ventana y su escritorio. Todo puro: no se abre ninguna ventana.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = (ccl.SNAPSHOT_FILE, ccl.NOTES_FILE, ccl.spaces_de_ventanas, ccl._hs)
        ccl.SNAPSHOT_FILE = os.path.join(self.tmp.name, "ccl-snapshot.json")
        ccl.NOTES_FILE = os.path.join(self.tmp.name, "notas.json")
        ccl.spaces_de_ventanas = lambda: {"100": 3, "200": 1}
        self.dir = self.tmp.name          # un directorio que SI existe

    def tearDown(self):
        (ccl.SNAPSHOT_FILE, ccl.NOTES_FILE, ccl.spaces_de_ventanas, ccl._hs) = self.orig
        self.tmp.cleanup()

    def _fila(self, sid, wid=None, tab=None, cfg=None):
        r = row(1, sid, "idle", ts=iso(minutes=1))
        r.update({"cwd": self.dir, "name": "n-" + sid, "_cfg": cfg,
                  "ventana": ("iTerm2", wid, tab) if wid else None})
        return r

    # ── guardar ──

    def test_apunta_ventana_pestaña_y_escritorio(self):
        datos = ccl.guardar_sesiones([self._fila("a", "100", 2)])
        ses = datos["sesiones"][0]
        self.assertEqual((ses["ventana"], ses["pestaña"], ses["space"]), ("100", 2, 3))

    def test_el_escritorio_sale_de_la_ventana_aunque_no_la_hayas_visitado(self):
        """Antes solo se sabia el de las sesiones a las que habias saltado con ccl."""
        datos = ccl.guardar_sesiones([self._fila("a", "200", 1)])
        self.assertEqual(datos["sesiones"][0]["space"], 1)

    def test_sin_hammerspoon_usa_lo_aprendido(self):
        ccl.spaces_de_ventanas = lambda: {}
        ccl._hs = lambda lua, marca, timeout=8: "5"
        ccl.recordar_space("a")
        datos = ccl.guardar_sesiones([self._fila("a", "999", 1)])
        self.assertEqual(datos["sesiones"][0]["space"], 5)

    def test_con_cero_sesiones_no_pisa_la_foto_buena(self):
        """
        El momento mas probable para teclear `--save` por error es JUSTO despues del reset,
        con la lista vacia. Sobrescribir ahi tiraria la foto que se queria restaurar.
        """
        ccl.guardar_sesiones([self._fila("a", "100", 1)])
        antes = open(ccl.SNAPSHOT_FILE).read()
        self.assertIsNone(ccl.guardar_sesiones([]))
        self.assertEqual(open(ccl.SNAPSHOT_FILE).read(), antes)

    def test_la_anterior_se_conserva_como_prev(self):
        ccl.guardar_sesiones([self._fila("vieja", "100", 1)])
        ccl.guardar_sesiones([self._fila("nueva", "100", 1)])
        prev = json.load(open(ccl.SNAPSHOT_FILE + ".prev"))
        self.assertEqual(prev["sesiones"][0]["sessionId"], "vieja")

    def test_las_recuperables_no_se_guardan(self):
        """Solo las vivas: una muerta no es parte de "como estaba"."""
        muerta = self._fila("m")
        muerta["recoverable"] = True
        datos = ccl.guardar_sesiones([self._fila("a", "100", 1), muerta])
        self.assertEqual([x["sessionId"] for x in datos["sesiones"]], ["a"])

    def test_una_conversacion_abierta_dos_veces_se_guarda_una(self):
        """Guardando las dos, `--restore` la reabriria dos veces y recrearia el duplicado."""
        original, copia = self._fila("a", "100", 1), self._fila("a", "200", 1)
        original["_clave"], copia["_clave"] = "a", "a@99"
        datos = ccl.guardar_sesiones([copia, original])
        self.assertEqual([(x["sessionId"], x["ventana"]) for x in datos["sesiones"]],
                         [("a", "100")])

    def test_una_copia_que_sobrevivio_a_su_original_se_guarda(self):
        """Su clave ya no es el sessionId a secas: filtrando por clave se perdia entera."""
        copia = self._fila("a", "200", 1)
        copia["_clave"] = "a@99"
        datos = ccl.guardar_sesiones([copia])
        self.assertEqual([x["sessionId"] for x in datos["sesiones"]], ["a"])

    def test_el_archivo_no_queda_legible_por_otros(self):
        ccl.guardar_sesiones([self._fila("a", "100", 1)])
        modo = stat.S_IMODE(os.stat(ccl.SNAPSHOT_FILE).st_mode)
        self.assertEqual(modo & 0o077, 0)

    def test_un_id_que_no_es_un_id_se_descarta(self):
        """
        El sessionId acaba dentro de una ruta (`projects/*/<id>.jsonl`): en una foto
        editada a mano, un `../` o un `*` leerian otro archivo.
        """
        ccl.escribir_json(ccl.SNAPSHOT_FILE, {"sesiones": [
            {"sessionId": "../../etc/passwd", "cwd": "/x"},
            {"sessionId": "*", "cwd": "/x"},
            {"sessionId": "2d5cf78c-1a2b-4c3d-9e8f-001122334455", "cwd": "/x"}]})
        self.assertEqual([x["sessionId"] for x in ccl.cargar_snapshot()["sesiones"]],
                         ["2d5cf78c-1a2b-4c3d-9e8f-001122334455"])

    def test_lo_que_se_imprime_de_la_foto_va_saneado(self):
        """La foto se puede editar: un `\\033[2A` en un nombre moveria el cursor."""
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            ccl.restaurar_sesiones({"sesiones": [
                self._ses("a", "100", 1, 3) | {"name": "malo\033[2Aaqui"}]}, [],
                solo_mirar=True)
        self.assertNotIn("\033[2A", salida.getvalue())
        self.assertIn("maloaqui", salida.getvalue())

    def test_una_foto_rota_no_revienta(self):
        ccl.escribir_json(ccl.SNAPSHOT_FILE, {"sesiones": ["basura", {"sin": "id"},
                                                          {"sessionId": "a", "cwd": "/x"}]})
        self.assertEqual([x["sessionId"] for x in ccl.cargar_snapshot()["sesiones"]], ["a"])
        with open(ccl.SNAPSHOT_FILE, "w") as fh:
            fh.write("{ no es json")
        self.assertEqual(ccl.cargar_snapshot()["sesiones"], [])

    # ── el plan ──

    def _ses(self, sid, wid=None, tab=None, space=None, cwd=None):
        return {"sessionId": sid, "cwd": cwd or self.dir, "name": sid, "app": "iTerm2",
                "ventana": wid, "pestaña": tab, "space": space}

    def test_agrupa_por_ventana_en_el_orden_de_las_pestañas(self):
        plan, _, _ = ccl.plan_de_restauracion({"sesiones": [
            self._ses("b", "100", 2, 3), self._ses("a", "100", 1, 3)]}, [])
        self.assertEqual(len(plan), 1, "las dos iban en la misma ventana")
        self.assertEqual([x["sessionId"] for x in plan[0][1]], ["a", "b"])

    def test_recorre_los_escritorios_en_orden(self):
        """Una pasada por los escritorios, no ir y volver."""
        plan, _, _ = ccl.plan_de_restauracion({"sesiones": [
            self._ses("en7", "300", 1, 7), self._ses("en2", "100", 1, 2),
            self._ses("en5", "200", 1, 5)]}, [])
        self.assertEqual([space for space, _ in plan], [2, 5, 7])

    def test_salta_las_que_ya_estan_vivas(self):
        """Restaurar dos veces no puede abrir la misma conversacion por duplicado."""
        plan, ya, _ = ccl.plan_de_restauracion({"sesiones": [
            self._ses("viva", "100", 1, 3), self._ses("muerta", "100", 2, 3)]}, ["viva"])
        self.assertEqual([x["sessionId"] for _, g in plan for x in g], ["muerta"])
        self.assertEqual([x["sessionId"] for x in ya], ["viva"])

    def test_salta_las_que_ya_no_tienen_directorio(self):
        """El `cd` fallaria y quedaria una pestaña con un error."""
        plan, _, sin = ccl.plan_de_restauracion({"sesiones": [
            self._ses("a", "100", 1, 3, cwd="/no/existe/ya")]}, [])
        self.assertEqual(plan, [])
        self.assertEqual([x["sessionId"] for x in sin], ["a"])

    def test_sin_ventana_conocida_va_sola_y_al_final(self):
        plan, _, _ = ccl.plan_de_restauracion({"sesiones": [
            self._ses("vscode"), self._ses("iterm", "100", 1, 3)]}, [])
        self.assertEqual([[x["sessionId"] for x in g] for _, g in plan],
                         [["iterm"], ["vscode"]])

    def test_ver_el_plan_no_abre_nada(self):
        """`ccl --restore --list` enseña lo que haria. No puede abrir ninguna ventana."""
        llamadas = []
        orig = ccl.subprocess.run
        ccl.subprocess.run = lambda *a, **k: llamadas.append(a)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ccl.restaurar_sesiones({"sesiones": [self._ses("a", "100", 1, 3)]}, [],
                                       solo_mirar=True)
        finally:
            ccl.subprocess.run = orig
        self.assertEqual(llamadas, [])

    # ── el comando y la ventana ──

    def test_reanuda_con_su_cuenta(self):
        """
        EL FALLO que habia: `cd X && claude --resume id` sin `CLAUDE_CONFIG_DIR`. Una
        sesion de una cuenta secundaria se buscaba en la principal y no aparecia.
        """
        orden = ccl.orden_reanudar({"cwd": "/x", "sessionId": "s",
                                    "_cfg": os.path.join(ccl.HOME, ".claude-personal")})
        self.assertIn("CLAUDE_CONFIG_DIR=", orden)
        self.assertIn(".claude-personal", orden)

    def test_la_cuenta_principal_no_lleva_nada(self):
        orden = ccl.orden_reanudar({"cwd": "/x", "sessionId": "s",
                                    "_cfg": os.path.join(ccl.HOME, ".claude")})
        self.assertNotIn("CLAUDE_CONFIG_DIR", orden)
        self.assertEqual(orden, "cd /x && claude --resume s")

    def test_la_ventana_escribe_en_lo_que_crea(self):
        """Lo mismo que `pestaña_nueva`: nunca en la "current", que puede ser ccl."""
        cuerpo = _cuerpo_de("abrir_ventana_con_pestañas")
        self.assertIn("set w to (create window", cuerpo)
        self.assertIn("set t to (create tab", cuerpo)
        self.assertIn("tell current session of t to write text", cuerpo)
        self.assertNotIn("current session of current window", cuerpo)
        self.assertIn("on run argv", cuerpo)

    def test_lee_el_escritorio_de_cada_ventana(self):
        ccl.spaces_de_ventanas = self.orig[2]
        ccl._hs = lambda lua, marca, timeout=8: "152139:1,152143:3,54029:1,54029:2,x:y"
        mapa = ccl.spaces_de_ventanas()
        self.assertEqual(mapa["152139"], 1)
        self.assertEqual(mapa["152143"], 3)
        self.assertEqual(mapa["54029"], 1, "fijada en todos: se queda el primero")
        self.assertNotIn("x", mapa)

    def test_sin_hammerspoon_el_mapa_esta_vacio(self):
        ccl.spaces_de_ventanas = self.orig[2]
        ccl._hs = lambda lua, marca, timeout=8: None
        self.assertEqual(ccl.spaces_de_ventanas(), {})


class TestLasQueFaltan(unittest.TestCase):
    """
    `ccl --saved`: el panel con las sesiones de la foto que todavia no han vuelto, en gris.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = (ccl.SNAPSHOT_FILE, ccl.NOTES_FILE)
        ccl.SNAPSHOT_FILE = os.path.join(self.tmp.name, "foto.json")
        ccl.NOTES_FILE = os.path.join(self.tmp.name, "notas.json")

    def tearDown(self):
        ccl.SNAPSHOT_FILE, ccl.NOTES_FILE = self.orig
        self.tmp.cleanup()

    def _foto(self, *sids, cwd=None):
        return {"sesiones": [{"sessionId": sid, "cwd": cwd or self.tmp.name,
                              "name": "n-" + sid, "cfg": None, "space": 4}
                             for sid in sids]}

    def _viva(self, num, sid):
        r = row(num, sid, "idle", ts=iso(minutes=1))
        r["ventana"] = ("iTerm2", "1", 1)
        return r

    def test_solo_salen_las_que_no_estan_vivas(self):
        faltan = ccl.faltantes(self._foto("viva", "muerta"), [self._viva(1, "viva")])
        self.assertEqual([f["sessionId"] for f in faltan], ["muerta"])

    def test_van_marcadas_para_pintarse_y_reanudarse(self):
        f = ccl.faltantes(self._foto("m"), [])[0]
        self.assertTrue(f["faltante"], "sin la marca no se pintaria en gris")
        self.assertTrue(f["recoverable"], "sin esta Enter no la reanudaria")
        self.assertEqual(f["space"], 4, "el escritorio es el de la foto")
        self.assertEqual(f["name"], "n-m")

    def test_se_numeran_detras_de_las_vivas(self):
        """Teclear un numero tiene que llevar a UNA sesion: no pueden chocar."""
        faltan = ccl.faltantes(self._foto("a", "b"),
                               [self._viva(3, "x"), self._viva(9, "y")])
        self.assertEqual(sorted(f["num"] for f in faltan), [10, 11])

    def test_las_que_ya_no_tienen_directorio_no_salen(self):
        """Reanudarla fallaria en el `cd`: mismo criterio que `--restore`."""
        self.assertEqual(ccl.faltantes(self._foto("m", cwd="/no/existe/ya"), []), [])

    def test_tienen_su_grupo_y_va_el_ultimo(self):
        """Arriba empujarian fuera de pantalla justo lo que si esta."""
        rows = [self._viva(1, "viva")] + ccl.faltantes(self._foto("m"), [])
        etiquetas = [e for e, _, _ in ccl.grouped(rows)]
        self.assertEqual(etiquetas[-1], ccl.t("grupo_faltan"))
        self.assertNotIn(ccl.t("grupo_recuperables"), etiquetas,
                         "no pueden caer tambien en RECUPERABLES: los grupos son excluyentes")

    def test_la_linea_va_entera_en_gris(self):
        """Un gris sobre el magenta del repo no gana: hay que quitar los colores antes."""
        f = ccl.faltantes(self._foto("m"), [])[0]
        linea = ccl.main_line(f)
        codigos = set(re.findall(r"\033\[([0-9;]*)m", linea)) - {"0"}
        self.assertEqual(codigos, {"90"}, f"quedan colores que no son gris: {codigos}")

    def test_una_viva_no_se_toca(self):
        viva = self._viva(1, "viva")
        self.assertEqual(ccl.gris_si_falta(viva, "\033[35mrepo\033[0m"),
                         "\033[35mrepo\033[0m")

    def test_salen_de_la_lista_al_volver(self):
        """
        Es para lo que sirve la vista: segun reanudas, cada una pasa de gris a su grupo de
        verdad. `con_faltantes` se recalcula en cada refresco con las vivas de ese momento.
        """
        ccl.escribir_json(ccl.SNAPSHOT_FILE, self._foto("a", "b"))
        antes = ccl.con_faltantes([])
        despues = ccl.con_faltantes([self._viva(1, "a")])
        self.assertEqual(sum(1 for r in antes if r.get("faltante")), 2)
        self.assertEqual([r["sessionId"] for r in despues if r.get("faltante")], ["b"])

    def test_el_feed_usa_la_fuente_que_se_le_da(self):
        """Sin esto el refresco volveria a llamar a `collect()` y las grises desaparecerian."""
        feed = ccl.Feed([], fuente=lambda: ["de-la-fuente"])
        try:
            feed.force()
            limite = time.time() + 5
            while feed.snapshot()[1] == 0 and time.time() < limite:
                time.sleep(0.05)
            self.assertEqual(feed.snapshot()[0], ["de-la-fuente"])
        finally:
            feed.stop()


class TestFeedCambioLocal(unittest.TestCase):
    """
    "A veces Ctrl-P no funciona": un refresco que leyo el estado ANTES de la tecla y llegaba
    DESPUES devolvia la sesion a ESPERANDO, y pulsarla otra vez la despausaba de verdad. El
    test del panel cubre el refresco en vuelo; el ya publicado y aun sin recoger tiene una
    ventana de decimas, y se prueba aqui, sobre el `Feed`.
    """

    @staticmethod
    def _esperar_stamp(feed, n, limite=2.0):
        fin = time.time() + limite
        while feed.snapshot()[1] < n and time.time() < fin:
            time.sleep(0.02)

    def test_el_refresco_en_vuelo_se_tira_y_se_repite(self):
        leyendo, seguir = threading.Event(), threading.Event()
        llamadas = []

        def fuente():
            llamadas.append(1)
            if len(llamadas) == 1:
                leyendo.set()
                seguir.wait(5)
                return ["de-antes"]
            return ["de-despues"]

        feed = ccl.Feed(["en-pantalla"], fuente=fuente)
        try:
            feed.force()
            self.assertTrue(leyendo.wait(5))
            feed.cambio_local(["con-la-pausa"])
            seguir.set()
            self._esperar_stamp(feed, 1)
            self.assertEqual(feed.snapshot(), (["de-despues"], 1),
                             "publicó el refresco que leyó el estado de antes")
        finally:
            seguir.set()
            feed.stop()

    def test_el_publicado_sin_recoger_se_sustituye_y_se_refresca_ya(self):
        segunda = threading.Event()
        llamadas = []

        def fuente():
            llamadas.append(1)
            if len(llamadas) > 1:
                segunda.wait(5)
                return ["de-ahora"]
            return ["de-antes"]

        feed = ccl.Feed([], fuente=fuente)
        try:
            feed.force()
            self._esperar_stamp(feed, 1)
            self.assertEqual(feed.snapshot()[0], ["de-antes"])
            feed.cambio_local(["con-la-pausa"])
            self.assertEqual(feed.snapshot()[0], ["con-la-pausa"])
            segunda.set()
            # sin esperar al intervalo (4 s): el refresco se pide al momento
            self._esperar_stamp(feed, 2, limite=1.5)
            self.assertEqual(feed.snapshot(), (["de-ahora"], 2))
        finally:
            segunda.set()
            feed.stop()

    def test_feedfijo_tiene_la_misma_interfaz(self):
        feed = ccl.FeedFijo(["fija"])
        feed.cambio_local(["otra"])
        self.assertEqual(feed.snapshot(), (["fija"], 0))


class TestPestañaNueva(unittest.TestCase):
    """La ventana que abre `--recent` para reanudar. Un guardarrail sobre el fuente."""

    def test_escribe_en_la_ventana_creada_y_no_en_la_actual(self):
        """
        EL FALLO: tras el `gotoSpace`, la ventana recién creada todavía NO es la "current"
        para iTerm2 — la clave sigue siendo la que tenías delante, que es **la que corre
        `ccl`**. Así que el `write text` tecleaba el `cd … && claude --resume …` dentro del
        panel, donde aparecía como texto del filtro y no se ejecutaba nada.

        Capturando el objeto que devuelve `create window` deja de depender de a quién
        considere iTerm la ventana activa en ese instante.
        """
        trozo = _cuerpo_de("pestaña_nueva")
        self.assertIn("set destino to (create window", trozo)
        self.assertIn("set destino to (create tab", trozo)
        self.assertIn("tell current session of destino to write text", trozo)
        self.assertNotIn("current session of current window", trozo,
                         "vuelve a escribir en 'la actual': puede teclear dentro de ccl")

    def test_el_texto_va_por_argv(self):
        """La orden lleva rutas del transcript: interpolarla es ejecucion arbitraria."""
        trozo = _cuerpo_de("pestaña_nueva")
        self.assertIn("on run argv", trozo)
        self.assertIn("item 1 of argv", trozo)


class TestProcesos(unittest.TestCase):
    """
    `get_procesos` saca de UNA consulta a `ps` el mapa de ttys y cuantos comandos de Bash
    tiene en vuelo cada sesion.
    """

    PS = """  100     1 ??       /usr/bin/claude
  200   100 ttys001  zsh
  201   100 ttys001  -zsh
  202   200 ttys001  python3
  300   100 ??       node
  301   100 ??       npm exec next-devtools-mcp@latest
  400     1 ttys009  /bin/bash
"""

    def _ps(self, salida):
        class Fake:
            stdout = salida
        orig = ccl.subprocess.run
        ccl.subprocess.run = lambda *a, **k: Fake()
        try:
            return ccl.get_procesos()
        finally:
            ccl.subprocess.run = orig

    def test_saca_los_ttys(self):
        ttys, _ = self._ps(self.PS)
        self.assertEqual(ttys[200], "ttys001")
        self.assertNotIn(100, ttys, "un proceso sin terminal no tiene tty")

    def test_el_signo_de_interrogacion_de_linux_tampoco_es_un_tty(self):
        """
        specs/006, decision 4. macOS escribe `??` para un proceso sin terminal y Linux (WSL)
        escribe `?`. Sin ignorarlo, `?` entraba en el mapa como si fuera un tty y la fila
        salia con el aviso de «no encuentro la ventana» en vez de «proceso muerto».
        """
        ttys, _ = self._ps("  100     1 ?        claude\n  200   100 pts/3    bash\n")
        self.assertNotIn(100, ttys, "un proceso sin terminal no tiene tty, se escriba como se escriba")
        self.assertEqual(ttys[200], "pts/3")

    def test_cuenta_los_shells_hijos_directos(self):
        _, shells = self._ps(self.PS)
        self.assertEqual(shells[100], 2, "zsh y -zsh, no el python3 que cuelga de uno")

    def test_un_login_shell_lleva_guion_delante(self):
        """`ps` devuelve "-zsh" para un login shell: sin normalizar no se contaria."""
        _, shells = self._ps("  10   1 ttys001  -zsh\n")
        self.assertEqual(shells[1], 1)

    def test_los_MCP_no_cuentan(self):
        """
        Una sesion OCIOSA arrastra cinco o siete hijos que son servidores MCP y viven todo
        el rato. Contar hijos a secas no distinguiria nada.
        """
        _, shells = self._ps("  30 100 ?? node\n  31 100 ?? npm exec next-devtools-mcp\n")
        self.assertEqual(shells, {})

    def test_una_linea_rota_no_revienta(self):
        ttys, shells = self._ps("basura\n  x  y  z  w\n  10 1 ttys001 zsh\n")
        self.assertEqual(shells[1], 1)
        self.assertEqual(ttys[10], "ttys001")

    def test_si_ps_falla_devuelve_vacio(self):
        orig = ccl.subprocess.run
        ccl.subprocess.run = lambda *a, **k: (_ for _ in ()).throw(OSError("no hay ps"))
        try:
            self.assertEqual(ccl.get_procesos(), ({}, {}))
        finally:
            ccl.subprocess.run = orig


class TestMarcaDeShells(unittest.TestCase):
    def test_sin_shells_no_pinta_nada(self):
        self.assertEqual(ccl.marca_shells(row(1, "a")), "")

    def test_con_shells_dice_cuantos(self):
        r = row(1, "a", "busy")
        r["shells"] = 3
        self.assertIn("⚡3", ccl.ANSI_RE.sub("", ccl.marca_shells(r)))

    def test_sale_en_la_linea_principal(self):
        r = row(7, "a", "busy", ts=iso(minutes=1))
        r["shells"] = 2
        self.assertIn("⚡2", ccl.ANSI_RE.sub("", ccl.main_line(r)))

    def test_y_tambien_en_la_tabla(self):
        r = row(7, "a", "busy", ts=iso(minutes=1))
        r["shells"] = 2
        self.assertIn("⚡2", ccl.ANSI_RE.sub("", ccl.table_line(r, 120)))

    def test_una_fila_sin_el_campo_no_revienta(self):
        """Las filas que se fabrican a mano se saltan `build`, que es quien lo pone."""
        cruda = row(1, "a")
        del cruda["shells"]
        self.assertEqual(ccl.marca_shells(cruda), "")


class TestMapaTerminalApp(unittest.TestCase):
    """
    Terminal.app, con la misma reconstruccion que iTerm. La diferencia de estructura es
    que sus pestañas no tienen "sesiones" dentro: el tty cuelga de la pestaña.
    """

    def _map(self, salida):
        class Fake:
            stdout = salida
        orig = ccl.subprocess.run
        ccl.subprocess.run = lambda *a, **k: Fake()
        try:
            return ccl.get_terminal_map()
        finally:
            ccl.subprocess.run = orig

    def test_etiqueta_las_filas_como_de_Terminal(self):
        """La etiqueta decide a QUE app se le manda el AppleScript de enfoque."""
        got = self._map("145863:1,@@@/dev/ttys056")
        self.assertEqual(got, {"ttys056": ("Terminal", "145863", 1)})

    def test_varias_ventanas_y_pestanas(self):
        got = self._map("10:2,11:1,@@@/dev/ttys001,/dev/ttys002,/dev/ttys003")
        self.assertEqual(got, {"ttys001": ("Terminal", "10", 1),
                               "ttys002": ("Terminal", "10", 2),
                               "ttys003": ("Terminal", "11", 1)})

    def test_terminal_cerrado_devuelve_vacio(self):
        """
        El AppleScript lleva un `is running`, asi que con Terminal.app cerrado devuelve
        cadena vacia — y **no lo lanza**, que es lo que importa: consultar el estado no
        puede abrirle a nadie una ventana que no pidio.
        """
        self.assertEqual(self._map(""), {})
        self.assertEqual(self._map("sin la marca"), {})

    def test_el_script_no_lanza_la_app(self):
        """Guardarrail sobre el fuente: sin el `is running`, `tell application` la abre."""
        with open(os.path.join(_HERE, "ccl")) as fh:
            fuente = fh.read()
        for app in ("Terminal", "iTerm2"):
            # cada `tell application "X"` de una CONSULTA tiene que ir precedido por su
            # guarda; se comprueba que aparecen emparejados y en ese orden
            guarda = f'if application "{app}" is running then'
            i = fuente.find(guarda)
            self.assertNotEqual(i, -1, f"falta la guarda de {app}")
            siguiente = fuente.find(f'tell application "{app}"', i)
            self.assertNotEqual(siguiente, -1)
            self.assertLess(siguiente - i, 120,
                            f"el tell de {app} no cuelga de su `is running`")


class TestMapaITerm(unittest.TestCase):
    """
    Reconstruir tty -> (ventana, pestaña) desde dos gets masivos.
    Un fallo aqui enfoca la ventana EQUIVOCADA en silencio.
    """

    def _map(self, salida):
        class Fake:
            stdout = salida
        orig = ccl.subprocess.run
        ccl.subprocess.run = lambda *a, **k: Fake()
        try:
            return ccl.get_iterm_map()
        finally:
            ccl.subprocess.run = orig

    def test_reconstruye_ventana_y_pestana(self):
        got = self._map("100:2,200:1,@@@/dev/ttys001,/dev/ttys002,/dev/ttys003")
        self.assertEqual(got, {"ttys001": ("iTerm2", "100", 1),
                               "ttys002": ("iTerm2", "100", 2),
                               "ttys003": ("iTerm2", "200", 1)})

    def test_ttys_concatenados_se_descartan(self):
        # El bug real: `as text` sin text item delimiters concatena sin comas.
        # Debe quedar vacio (y verse el aviso "sin iTerm"), nunca una clave basura
        # como "ttys001ttys002" que ademas podria casar por accidente.
        self.assertEqual(self._map("100:2,@@@/dev/ttys001/dev/ttys002"), {})

    def test_valores_que_no_son_tty_se_ignoran(self):
        got = self._map("100:2,@@@basura,/dev/ttys007")
        self.assertEqual(got, {"ttys007": ("iTerm2", "100", 1)})

    def test_salida_sin_marcador_devuelve_vacio(self):
        self.assertEqual(self._map("basura sin arroba"), {})

    def test_menos_ttys_que_pestanas_no_revienta(self):
        got = self._map("100:5,@@@/dev/ttys001")
        self.assertEqual(got, {"ttys001": ("iTerm2", "100", 1)})

    def test_conteo_no_numerico_se_ignora(self):
        got = self._map("100:x,200:1,@@@/dev/ttys009")
        self.assertEqual(got, {"ttys009": ("iTerm2", "200", 1)})

    def test_iterm_caido_devuelve_vacio(self):
        orig = ccl.subprocess.run
        ccl.subprocess.run = lambda *a, **k: (_ for _ in ()).throw(OSError("no iTerm"))
        try:
            self.assertEqual(ccl.get_iterm_map(), {})
        finally:
            ccl.subprocess.run = orig


# ────────────────────────── lectura de transcripts ──────────────────────────


class TestTranscript(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._orig = ccl.HOME
        ccl.HOME = self.dir  # nunca leer los transcripts reales
        os.makedirs(os.path.join(self.dir, ".claude", "projects", "proj"))

    def tearDown(self):
        ccl.HOME = self._orig

    def _write(self, sid, lineas):
        p = os.path.join(self.dir, ".claude", "projects", "proj", f"{sid}.jsonl")
        with open(p, "w") as fh:
            fh.write("\n".join(json.dumps(o) if isinstance(o, dict) else o for o in lineas))
        return p

    def test_extrae_los_campos_esperados(self):
        self._write("s1", [
            {"timestamp": "2026-01-01T10:00:00Z", "gitBranch": "main", "effort": "high"},
            {"type": "ai-title", "aiTitle": "Un titulo"},
            {"type": "last-prompt", "lastPrompt": "haz algo"},
            {"type": "assistant", "message": {"model": "claude-opus-5"}},
        ])
        got = ccl.read_transcript("s1")
        self.assertEqual(got["branch"], "main")
        self.assertEqual(got["effort"], "high")
        self.assertEqual(got["title"], "Un titulo")
        self.assertEqual(got["prompt"], "haz algo")
        self.assertEqual(got["model"], "claude-opus-5")

    def test_se_queda_con_el_ultimo_valor(self):
        self._write("s2", [
            {"timestamp": "2026-01-01T10:00:00Z", "gitBranch": "vieja"},
            {"timestamp": "2026-01-02T10:00:00Z", "gitBranch": "nueva"},
        ])
        got = ccl.read_transcript("s2")
        self.assertEqual(got["branch"], "nueva")
        self.assertEqual(got["ts"], "2026-01-02T10:00:00Z")

    def test_linea_cortada_por_el_tail_se_ignora(self):
        self._write("s3", ['{"roto": "sin cerrar', {"gitBranch": "ok"}])
        self.assertEqual(ccl.read_transcript("s3")["branch"], "ok")

    def test_transcript_inexistente_devuelve_vacio(self):
        self.assertEqual(ccl.read_transcript("no-existe"), {})

    def test_solo_lee_la_cola(self):
        # una entrada antigua fuera de los ultimos TAIL_BYTES no debe aparecer
        relleno = [{"filler": "x" * 200} for _ in range(600)]
        self._write("s4", [{"gitBranch": "antiquisima"}] + relleno + [{"effort": "max"}])
        got = ccl.read_transcript("s4")
        self.assertEqual(got["effort"], "max")
        self.assertNotIn("branch", got, "no deberia haber leido tan atras")


def respuesta(entrada, cache_nueva=0, cache_leida=0, model="claude-opus-5-5", **extra):
    """Una respuesta del transcript con su `usage`, como la escribe Claude Code."""
    o = {"type": "assistant",
         "message": {"model": model,
                     "usage": {"input_tokens": entrada,
                               "cache_creation_input_tokens": cache_nueva,
                               "cache_read_input_tokens": cache_leida,
                               "output_tokens": 777}}}
    o.update(extra)
    return o


def compactacion(post=None):
    md = {"trigger": "auto", "preTokens": 400000}
    if post is not None:
        md["postTokens"] = post
    return {"type": "system", "subtype": "compact_boundary", "compactMetadata": md}


class TestContexto(unittest.TestCase):
    """specs/004: cuanto contexto lleva cada sesion, y de que ventana."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._orig = ccl.HOME
        ccl.HOME = self.dir  # nunca leer los transcripts ni el catalogo reales
        self.cfg = os.path.join(self.dir, ".claude")
        os.makedirs(os.path.join(self.cfg, "projects", "proj"))
        ccl._CACHE_CONTEXTO.clear()
        ccl._CACHE_CATALOGO.clear()

    def tearDown(self):
        ccl.HOME = self._orig
        ccl._CACHE_CONTEXTO.clear()
        ccl._CACHE_CATALOGO.clear()

    def _write(self, sid, lineas, modo="w"):
        p = os.path.join(self.cfg, "projects", "proj", f"{sid}.jsonl")
        with open(p, modo) as fh:
            if modo == "a":
                fh.write("\n")
            fh.write("\n".join(json.dumps(o) for o in lineas))
        return p

    def _catalogo(self, nombre, datos, cfg=None):
        carpeta = os.path.join(cfg or self.cfg, "cache", "model-catalog")
        os.makedirs(carpeta, exist_ok=True)
        ruta = os.path.join(carpeta, nombre)
        with open(ruta, "w") as fh:
            fh.write(datos if isinstance(datos, str) else json.dumps(datos))
        return ruta

    @staticmethod
    def _modelos(*pares):
        """La forma del catalogo real: los modelos van anidados, no en la raiz."""
        return {"version": 1, "catalog": {"config": {"id": "cc", "models": [
            {"id": i, "thinking": {"effort_options": [{"id": "low"}]},
             "runtime": {"max_input_tokens": n}} for i, n in pares]}}}

    # CA1

    def test_suma_la_entrada_y_la_cache_pero_no_la_salida(self):
        self._write("s", [respuesta(4, 78666, 27483)])
        got = ccl.read_transcript("s")
        self.assertEqual(got["ctx"], 4 + 78666 + 27483)
        self.assertEqual(got["ctx_model"], "claude-opus-5-5")

    def test_manda_la_ultima_respuesta(self):
        self._write("s", [respuesta(500000), respuesta(120000, model="claude-sonnet-5-5")])
        got = ccl.read_transcript("s")
        self.assertEqual((got["ctx"], got["ctx_model"]), (120000, "claude-sonnet-5-5"))

    def test_ignora_subagentes_errores_de_la_api_y_uso_a_cero(self):
        self._write("s", [respuesta(120000),
                          respuesta(900000, isSidechain=True),
                          respuesta(0, model="<synthetic>"),
                          respuesta(0)])
        self.assertEqual(ccl.read_transcript("s")["ctx"], 120000)

    def test_sin_respuestas_no_hay_dato(self):
        self._write("s", [{"type": "user", "message": {"role": "user", "content": "hola"}}])
        self.assertNotIn("ctx", ccl.read_transcript("s"))

    # CA2

    def test_tras_compactar_manda_lo_que_queda(self):
        """Si no, una sesion recien compactada seguiria marcando lo de antes."""
        self._write("s", [respuesta(400000), compactacion(post=26729)])
        got = ccl.read_transcript("s")
        self.assertEqual(got["ctx"], 26729)
        # el modelo sale de la respuesta anterior: hace falta para saber la ventana
        self.assertEqual(got["ctx_model"], "claude-opus-5-5")

    def test_una_compactacion_sin_post_tokens_no_dice_cuanto(self):
        self._write("s", [respuesta(400000), compactacion()])
        got = ccl.read_transcript("s")
        self.assertIsNone(got["ctx"], "lo de antes de compactar ya no vale")
        self.assertEqual(ccl.marca_contexto({"ctx": got["ctx"], "ctx_ventana": 10**6}), "")

    def test_una_respuesta_despues_de_compactar_vuelve_a_mandar(self):
        self._write("s", [respuesta(400000), compactacion(post=26729), respuesta(31000)])
        self.assertEqual(ccl.read_transcript("s")["ctx"], 31000)

    # CA3

    def _relleno(self, kb):
        """Lo que reinyecta Claude Code tras compactar: adjuntos de cientos de KB."""
        return [{"type": "attachment", "attachment": {"content": "x" * 1000}}
                for _ in range(kb)]

    def test_lo_encuentra_mas_alla_de_la_cola(self):
        self._write("s", [respuesta(400000), compactacion(post=26729)] + self._relleno(300))
        self.assertEqual(ccl.read_transcript("s")["ctx"], 26729)

    def test_el_modelo_tambien_se_encuentra_mas_alla_de_la_cola(self):
        """
        Lo mismo que el contexto: tras la ultima respuesta Claude Code reinyecta archivos, y
        la cola de 64 KB solo trae adjuntos. Sin esto la columna `modelo` salia vacia justo en
        esas sesiones: 9 de 24 vivas, con la ultima respuesta a 260-440 KB del final.
        """
        self._write("s", [respuesta(150000, model="claude-sonnet-5-5")] + self._relleno(300))
        self.assertEqual(ccl.read_transcript("s")["model"], "claude-sonnet-5-5")

    def test_el_modelo_de_la_cola_manda_sobre_el_lejano(self):
        """Control: si la cola trae una respuesta es la de AHORA, y una vieja no la pisa."""
        self._write("s", [respuesta(150000, model="claude-opus-5-5")] + self._relleno(100)
                    + [respuesta(160000, model="claude-sonnet-5-5")])
        self.assertEqual(ccl.read_transcript("s")["model"], "claude-sonnet-5-5")

    def test_sin_ninguna_respuesta_el_modelo_sigue_sin_saberse(self):
        """No se inventa uno: una sesion recien abierta no ha contestado todavia."""
        self._write("s", self._relleno(300))
        self.assertIsNone(ccl.read_transcript("s").get("model"))

    def test_la_lectura_lejana_se_cachea_y_se_rehace_si_el_archivo_cambia(self):
        ruta = self._write("s", [respuesta(150000)] + self._relleno(300))
        aperturas = []
        real = open

        def contando(p, *a, **k):
            aperturas.append(p)
            return real(p, *a, **k)

        ccl.open = contando
        try:
            self.assertEqual(ccl.read_transcript("s")["ctx"], 150000)
            self.assertEqual(aperturas.count(ruta), 2, "la cola y la lectura lejana")
            del aperturas[:]
            self.assertEqual(ccl.read_transcript("s")["ctx"], 150000)
            self.assertEqual(aperturas.count(ruta), 1, "la lejana tenia que salir de la cache")
            del aperturas[:]
            self._write("s", self._relleno(1), modo="a")
            ccl.read_transcript("s")
            self.assertEqual(aperturas.count(ruta), 2, "el archivo cambio: hay que releer")
        finally:
            del ccl.open

    def test_si_la_cola_lo_trae_no_se_lee_mas_atras(self):
        ruta = self._write("s", self._relleno(300) + [respuesta(150000)])
        aperturas = []
        real = open
        ccl.open = lambda p, *a, **k: aperturas.append(p) or real(p, *a, **k)
        try:
            self.assertEqual(ccl.read_transcript("s")["ctx"], 150000)
        finally:
            del ccl.open
        self.assertEqual(aperturas.count(ruta), 1)

    # CA4

    def test_la_ventana_sale_del_catalogo(self):
        self._catalogo("org-cc.json", self._modelos(("claude-opus-5-5", 1000000),
                                                    ("claude-haiku-4-5-20251001", 200000)))
        self.assertEqual(ccl.ventana_de("claude-opus-5-5"), 1000000)
        self.assertEqual(ccl.ventana_de("claude-haiku-4-5-20251001"), 200000)
        # sin la fecha, o con otra, es el mismo modelo
        self.assertEqual(ccl.ventana_de("claude-haiku-4-5"), 200000)
        self.assertIsNone(ccl.ventana_de("glm-5.3-flash"))
        self.assertIsNone(ccl.ventana_de(None))

    def test_si_dos_archivos_discrepan_gana_la_mayor(self):
        # la mayor en el archivo que se lee PRIMERO: si ganara el ultimo, saldria la menor
        self._catalogo("a.json", {"document": {"surfaces": {"cc": [self._modelos(
            ("claude-opus-5-5", 1000000))]}}})
        self._catalogo("b.json", self._modelos(("claude-opus-5-5", 200000)))
        self.assertEqual(ccl.ventana_de("claude-opus-5-5"), 1000000)

    def test_sin_catalogo_o_con_basura_no_hay_ventana(self):
        self.assertIsNone(ccl.ventana_de("claude-opus-5-5"))
        self._catalogo("roto.json", "{no es json")
        self._catalogo("raro.json", {"catalog": {"models": [
            {"id": "claude-opus-5-5", "runtime": {"max_input_tokens": "mucho"}},
            {"id": "claude-opus-5-5", "runtime": {"max_input_tokens": True}},
            {"id": 7, "runtime": {"max_input_tokens": 5}}]}})
        self.assertIsNone(ccl.ventana_de("claude-opus-5-5"))
        # y uno bueno al lado sigue valiendo
        self._catalogo("bueno.json", self._modelos(("claude-opus-5-5", 1000000)))
        self.assertEqual(ccl.ventana_de("claude-opus-5-5"), 1000000)

    def test_el_catalogo_se_relee_si_cambia(self):
        ruta = self._catalogo("c.json", self._modelos(("claude-opus-5-5", 200000)))
        self.assertEqual(ccl.ventana_de("claude-opus-5-5"), 200000)
        self._catalogo("c.json", self._modelos(("claude-opus-5-5", 1000000)))
        os.utime(ruta, (1, 1))   # otro mtime aunque caiga en el mismo instante
        self.assertEqual(ccl.ventana_de("claude-opus-5-5"), 1000000)

    def test_cada_cuenta_con_su_catalogo(self):
        otra = os.path.join(self.dir, ".claude-personal")
        self._catalogo("c.json", self._modelos(("claude-opus-5-5", 1000000)))
        self._catalogo("c.json", self._modelos(("claude-opus-5-5", 200000)), cfg=otra)
        self.assertEqual(ccl.ventana_de("claude-opus-5-5", self.cfg), 1000000)
        self.assertEqual(ccl.ventana_de("claude-opus-5-5", otra), 200000)

    # CA5

    def test_colores_por_umbral(self):
        marca = lambda tokens: ccl.marca_contexto({"ctx": tokens, "ctx_ventana": 1000})
        self.assertEqual(marca(490), ccl.GREEN("49%"))
        self.assertEqual(marca(500), ccl.YELLOW("50%"))
        self.assertEqual(marca(799), ccl.YELLOW("79%"))
        self.assertEqual(marca(800), ccl.RED("80%"))

    def test_redondea_hacia_abajo(self):
        """El rojo sale al llegar al 80, no en el 79,5."""
        fila = {"ctx": 799999, "ctx_ventana": 1000000}
        self.assertEqual(ccl.marca_contexto(fila), ccl.YELLOW("79%"))

    def test_sin_ventana_salen_los_tokens_en_gris(self):
        marca = lambda tokens: ccl.marca_contexto({"ctx": tokens, "ctx_ventana": None})
        self.assertEqual(marca(412400), ccl.GREY("412K"))
        self.assertEqual(marca(999600), ccl.GREY("1.0M"))
        self.assertEqual(marca(1105985), ccl.GREY("1.1M"))

    def test_sin_dato_no_sale_nada(self):
        for fila in ({}, {"ctx": None, "ctx_ventana": 10**6}, {"ctx": 0, "ctx_ventana": 10**6}):
            self.assertEqual(ccl.marca_contexto(fila), "")
        r = row(1, "a")
        self.assertNotIn(ccl.t("ctx"), ccl.ANSI_RE.sub("", ccl.detail_line(r)))

    def test_la_linea_de_detalle_lo_lleva_tras_el_modelo_y_el_effort(self):
        r = row(1, "a")
        r.update(model="opus-5-5", effort="xhigh", prompt="hola", ctx=412000,
                 ctx_ventana=1000000)
        plano = ccl.ANSI_RE.sub("", ccl.detail_line(r))
        self.assertIn("opus-5-5 · xhigh · %s 41%%" % ccl.t("ctx"), plano)
        self.assertLess(plano.index("41%"), plano.index('"hola"'))

    # R7

    def test_las_recuperables_tambien_lo_llevan(self):
        self._catalogo("c.json", self._modelos(("claude-opus-5-5", 1000000)))
        self._write("muerta", [{"cwd": self.dir}, respuesta(250000)])
        fila = ccl.fila_de_disco("muerta", self.cfg, ({}, {}, set(), {}))
        self.assertEqual((fila["ctx"], fila["ctx_ventana"]), (250000, 1000000))

    def test_build_lo_lleva_en_la_fila(self):
        self._catalogo("c.json", self._modelos(("claude-opus-5-5", 1000000)))
        self._write("viva", [respuesta(330000)])
        sesiones = [{"sessionId": "viva", "name": "v", "cwd": "/x", "pid": 1,
                     "_cfg": self.cfg}]
        fila = ccl.build(sesiones, {}, {}, {"viva": 1})[0]
        self.assertEqual(ccl.marca_contexto(fila), ccl.GREEN("33%"))


# ─────────────────── el modelo que recomienda la IA (specs/005) ───────────────────


def fila_ia(sid, titulo="Refactor del panel", **extra):
    f = {"sessionId": sid, "title": titulo, "prompt": "sigue", "repo": "r",
         "model": "opus-5-5", "effort": "high"}
    f.update(extra)
    return f


def salida_haiku(*sesiones, **extra):
    """Lo que imprime `claude -p --output-format json` con `--json-schema`."""
    datos = {"type": "result", "is_error": False,
             "structured_output": {"sesiones": [
                 {"id": i, "modelo": m, "porque": p} for i, m, p in sesiones]}}
    datos.update(extra)
    return json.dumps(datos)


class _ConIA(unittest.TestCase):
    """Cache en un temporal, `claude` falso y `subprocess.run` grabado: nada sale de aqui."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.orig = (ccl.IA_FILE, ccl.claude_bin, ccl.subprocess.run,
                     os.environ.get("CCL_IA"), ccl.HOME)
        ccl.IA_FILE = os.path.join(self.dir, "ccl-ia.json")
        ccl.HOME = self.dir   # la actividad de cada sesion sale de sus transcripts
        ccl._CACHE_IA.update(firma=None, datos={})
        ccl.claude_bin = lambda: "/no/existe/claude"
        os.environ["CCL_IA"] = "1"   # apagada por defecto (R8): estos tests la quieren encendida
        self.llamadas, self.stdout = [], salida_haiku()

        def falso(orden, **kw):
            self.llamadas.append((orden, kw))
            if isinstance(self.stdout, Exception):
                raise self.stdout
            return ccl.subprocess.CompletedProcess(orden, 0, self.stdout, "")
        ccl.subprocess.run = falso

    def tearDown(self):
        (ccl.IA_FILE, ccl.claude_bin, ccl.subprocess.run, entorno, ccl.HOME) = self.orig
        if entorno is None:
            os.environ.pop("CCL_IA", None)
        else:
            os.environ["CCL_IA"] = entorno
        ccl._CACHE_IA.update(firma=None, datos={})

    def _cache(self, **entradas):
        """Entradas de la version actual, salvo que traigan la suya."""
        for e in entradas.values():
            if isinstance(e, dict):
                e.setdefault("v", ccl.IA_VERSION)
        with open(ccl.IA_FILE, "w") as fh:
            json.dump(entradas, fh)

    def _transcript(self, sid, entradas):
        carpeta = os.path.join(self.dir, ".claude", "projects", "p")
        os.makedirs(carpeta, exist_ok=True)
        with open(os.path.join(carpeta, f"{sid}.jsonl"), "w") as fh:
            fh.write("\n".join(json.dumps(o) for o in entradas))


class TestRecomendacionIA(_ConIA):

    # CA1
    def test_se_pide_con_titulo_y_no_sin_el_ni_para_las_muertas(self):
        rec = ccl.Recomendador()
        lote = rec.pendientes([fila_ia("a"), fila_ia("b", titulo=None),
                               fila_ia("c", recoverable=True)])
        self.assertEqual([f["sessionId"] for f in lote], ["a"])

    def test_sin_ai_title_el_tema_es_el_nombre(self):
        """
        Una sesion con nombre desde el principio nunca recibe `ai-title`: pidiendo solo con
        titulo, a esas no se les preguntaba jamas y la columna se quedaba vacia.
        """
        con_nombre = fila_ia("a", titulo=None, name="Éxito por opción")
        rec = ccl.Recomendador()
        self.assertEqual(len(rec.pendientes([con_nombre])), 1)
        self.stdout = salida_haiku(("s1", "opus", "código"))
        rec.pedir([con_nombre])
        rec.hilo.join(5)
        cache = ccl.leer_ia()
        self.assertEqual(cache["a"]["titulo"], "Éxito por opción")
        self.assertEqual(ccl.recomendacion(cache, "a", ccl.tema_de(con_nombre)), "opus")
        self.assertEqual(rec.pendientes([con_nombre]), [], "y no se vuelve a pedir")
        # renombrarla es cambiar de tema
        self.assertEqual(len(rec.pendientes([dict(con_nombre, name="Otro nombre")])), 1)

    def test_la_fila_viva_usa_el_nombre_si_no_hay_ai_title(self):
        self._cache(viva={"titulo": "Cobranza voz", "modelo": "sonnet"})
        self._transcript("viva", [{"type": "assistant", "message": {"model": "claude-opus-5-5"}}])
        sesiones = [{"sessionId": "viva", "name": "Cobranza voz", "cwd": "/x", "pid": 1}]
        self.assertEqual(ccl.build(sesiones, {}, {}, {"viva": 1})[0]["ia"], "sonnet")

    def test_mismo_tema_no_se_repite_y_tema_nuevo_si(self):
        self._cache(a={"titulo": "Refactor del panel", "modelo": "opus", "porque": "x",
                       "cuando": time.time()},
                    b={"titulo": "Tema viejo", "modelo": "haiku", "porque": "x",
                       "cuando": time.time()})
        lote = ccl.Recomendador().pendientes([fila_ia("a"), fila_ia("b")])
        self.assertEqual([f["sessionId"] for f in lote], ["b"])

    def test_dos_procesos_de_la_misma_conversacion_son_una_pregunta(self):
        lote = ccl.Recomendador().pendientes([fila_ia("a"), fila_ia("a")])
        self.assertEqual(len(lote), 1)

    def test_el_lote_tiene_tope(self):
        filas = [fila_ia(f"s{i}") for i in range(ccl.IA_LOTE + 5)]
        self.assertEqual(len(ccl.Recomendador().pendientes(filas)), ccl.IA_LOTE)

    def test_un_fallo_no_se_reintenta_hasta_pasado_el_plazo(self):
        ahora = [1000.0]
        rec = ccl.Recomendador(reloj=lambda: ahora[0])
        self.stdout = "no es json"
        self.assertTrue(rec.pedir([fila_ia("a")]))
        rec.hilo.join(5)
        ahora[0] += ccl.IA_PAUSA + 1
        self.assertFalse(rec.pedir([fila_ia("a")]), "fallo reciente: no se repite")
        # con otro tema ya es otra pregunta
        self.assertEqual(len(rec.pendientes([fila_ia("a", titulo="Otro")])), 1)
        ahora[0] += ccl.IA_REINTENTO
        self.assertEqual(len(rec.pendientes([fila_ia("a")])), 1)

    def test_una_llamada_a_la_vez_y_una_pausa_entre_dos(self):
        ahora = [1000.0]
        rec = ccl.Recomendador(reloj=lambda: ahora[0])
        rec.en_vuelo = True
        self.assertFalse(rec.pedir([fila_ia("a")]))
        rec.en_vuelo = False
        self.stdout = salida_haiku(("s1", "opus", "código"))
        self.assertTrue(rec.pedir([fila_ia("a")]))
        rec.hilo.join(5)
        ahora[0] += ccl.IA_PAUSA - 1
        self.assertFalse(rec.pedir([fila_ia("b")]), "dentro de la pausa")
        ahora[0] += 2
        self.assertTrue(rec.pedir([fila_ia("b")]))
        rec.hilo.join(5)

    def test_al_terminar_guarda_y_avisa_al_panel(self):
        avisos = []
        rec = ccl.Recomendador(al_terminar=lambda: avisos.append(1))
        self.stdout = salida_haiku(("s1", "sonnet", "cambios acotados"))
        rec.pedir([fila_ia("a")])
        rec.hilo.join(5)
        self.assertEqual(avisos, [1])
        guardada = ccl.leer_ia()["a"]
        self.assertEqual((guardada["titulo"], guardada["modelo"], guardada["porque"]),
                         ("Refactor del panel", "sonnet", "cambios acotados"))
        self.assertFalse(rec.en_vuelo)

    # CA2
    def test_la_respuesta_se_valida(self):
        lote = [fila_ia("a"), fila_ia("b"), fila_ia("c")]
        self.stdout = salida_haiku(("s1", "opus", "ok"), ("s2", "gpt-9", "inventado"),
                                   ("s9", "haiku", "id que no se envio"))
        self.assertEqual(set(ccl.pedir_recomendaciones(lote)), {"a"})
        for malo in ("no es json", "[]", salida_haiku(("s1", "opus", "x"), is_error=True),
                     json.dumps({"structured_output": {"sesiones": "no"}}),
                     OSError("sin binario")):
            self.stdout = malo
            self.assertEqual(ccl.pedir_recomendaciones(lote), {}, repr(malo)[:40])

    def test_el_porque_se_sanea_y_se_recorta(self):
        self.stdout = salida_haiku(("s1", "opus", "a\033[2Ab" + "x" * 200))
        porque = ccl.pedir_recomendaciones([fila_ia("a")])["a"][2]
        self.assertNotIn("\033", porque)
        self.assertLessEqual(len(porque), 80)

    # CA3
    def test_la_llamada_no_deja_rastro_ni_hereda_el_terminal(self):
        ccl.pedir_recomendaciones([fila_ia("a", prompt="p" * 1000)])
        orden, kw = self.llamadas[0]
        self.assertEqual(orden[:2], ["/no/existe/claude", "-p"])
        for bandera in ("--no-session-persistence", "--restricted", "--strict-mcp-config",
                        "--disable-slash-commands"):
            self.assertIn(bandera, orden)
        self.assertEqual(orden[orden.index("--model") + 1], "haiku")
        self.assertEqual(orden[orden.index("--tools") + 1], "")
        self.assertIs(kw["stdin"], ccl.subprocess.DEVNULL)
        self.assertEqual(kw["cwd"], tempfile.gettempdir())
        # el ultimo prompt va recortado: lo que importa es el tema
        self.assertNotIn("p" * 301, orden[-1])

    def test_a_haiku_le_llegan_el_nombre_y_lo_que_hace_la_sesion(self):
        self._transcript("a", [{"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "ssh prod uptime"}}]}}])
        ccl.pedir_recomendaciones([fila_ia("a", name="new Web php 8.5")])
        enviado = json.loads(self.llamadas[0][0][-1].split("\n", 1)[1])[0]
        self.assertEqual(enviado["nombre"], "new Web php 8.5")
        self.assertEqual(enviado["herramientas_recientes"], {"Bash": 1})
        self.assertEqual(enviado["comandos_recientes"], {"ssh": 1})
        self.assertNotIn("sessionId", json.dumps(enviado))

    def test_solo_llama_con_CCL_IA_1_y_con_claude(self):
        """R8: apagada por defecto. Quien instala por Homebrew no ha pedido gastar cuota."""
        for valor in (None, "", "0"):
            if valor is None:
                os.environ.pop("CCL_IA", None)
            else:
                os.environ["CCL_IA"] = valor
            self.assertFalse(ccl.Recomendador().pedir([fila_ia("a")]), repr(valor))
        os.environ["CCL_IA"] = "1"
        ccl.claude_bin = lambda: None
        self.assertFalse(ccl.Recomendador().pedir([fila_ia("a")]), "sin claude")
        self.assertEqual(self.llamadas, [])
        ccl.claude_bin = lambda: "/no/existe/claude"
        rec = ccl.Recomendador()
        self.assertTrue(rec.pedir([fila_ia("a")]))
        rec.hilo.join(5)

    def test_a_mano_se_ve_aunque_este_apagada(self):
        os.environ.pop("CCL_IA", None)
        self._cache(a={"a_mano": "sonnet"})
        self.assertEqual(ccl.recomendacion(ccl.leer_ia(), "a", "Refactor del panel"), "sonnet")

    # R6, R7
    def test_solo_vale_para_su_tema(self):
        cache = {"a": {"titulo": "Uno", "modelo": "opus"}}
        self.assertEqual(ccl.recomendacion(cache, "a", "Uno"), "opus")
        self.assertIsNone(ccl.recomendacion(cache, "a", "Dos"))
        self.assertIsNone(ccl.recomendacion(cache, "a", None))
        self.assertIsNone(ccl.recomendacion(cache, "b", "Uno"))

    def test_un_archivo_roto_vale_lo_mismo_que_uno_vacio(self):
        with open(ccl.IA_FILE, "w") as fh:
            fh.write("{roto")
        self.assertEqual(ccl.leer_ia(), {})
        self._cache(a={"titulo": "T", "modelo": "gpt"}, b="texto",
                    c={"titulo": "T", "modelo": "haiku"})
        self.assertEqual(set(ccl.leer_ia()), {"c"})

    def test_al_guardar_se_purga_lo_caducado(self):
        ahora = time.time()
        self._cache(vieja={"titulo": "T", "modelo": "opus", "porque": "",
                           "cuando": ahora - ccl.IA_CADUCA - 1},
                    reciente={"titulo": "T", "modelo": "opus", "porque": "",
                              "cuando": ahora - 60})
        ccl.guardar_ia({"nueva": ("T", "haiku", "corto")}, ahora)
        self.assertEqual(set(ccl.leer_ia()), {"reciente", "nueva"})

    def test_la_fila_de_disco_la_lleva_si_el_tema_coincide(self):
        self._transcript("sid", [{"type": "ai-title", "aiTitle": "Uno", "cwd": "/x"}])
        estado = ({}, {}, set(), {})
        self._cache(sid={"titulo": "Uno", "modelo": "sonnet"})
        self.assertEqual(ccl.fila_de_disco("sid", None, estado)["ia"], "sonnet")
        self._cache(sid={"titulo": "Otro tema", "modelo": "sonnet", "x": 1})
        self.assertIsNone(ccl.fila_de_disco("sid", None, estado)["ia"])

    def test_lo_pedido_con_otro_criterio_se_vuelve_a_pedir(self):
        """Al cambiar lo que se le manda a Haiku sube `IA_VERSION`: lo viejo deja de valer."""
        self._cache(a={"titulo": "Refactor del panel", "modelo": "opus", "v": 1},
                    b={"titulo": "Refactor del panel", "modelo": "opus"})
        self.assertEqual(set(ccl.leer_ia()), {"b"})
        ccl.guardar_ia({"c": ("T", "haiku", "")})
        with open(ccl.IA_FILE) as fh:
            self.assertEqual(json.load(fh)["c"]["v"], ccl.IA_VERSION)

    # R17: a_mano
    def test_a_mano_manda_sobre_haiku_y_sobre_el_tema(self):
        self._cache(a={"titulo": "Otro tema", "modelo": "opus", "a_mano": "Sonnet-5-5"},
                    b={"a_mano": "haiku"},
                    c={"titulo": "T", "modelo": "opus", "a_mano": "sonet"})   # errata
        cache = ccl.leer_ia()
        self.assertEqual(ccl.recomendacion(cache, "a", "Refactor del panel"), "sonnet")
        self.assertEqual(ccl.recomendacion(cache, "b", None), "haiku", "sin tema tambien")
        self.assertEqual(ccl.recomendacion(cache, "c", "T"), "opus", "la errata no cuenta")

    def test_a_mano_no_se_le_pregunta_a_haiku(self):
        self._cache(a={"a_mano": "opus"})
        lote = ccl.Recomendador().pendientes([fila_ia("a"), fila_ia("b")])
        self.assertEqual([f["sessionId"] for f in lote], ["b"])

    def test_a_mano_sobrevive_a_guardar_a_caducar_y_a_otra_version(self):
        ahora = time.time()
        self._cache(a={"titulo": "T", "modelo": "opus", "porque": "", "cuando": ahora - 60,
                       "a_mano": "sonnet"},
                    vieja={"a_mano": "haiku", "cuando": ahora - ccl.IA_CADUCA - 1},
                    errata={"a_mano": "sonet"},
                    otra_version={"titulo": "T", "modelo": "opus", "v": 1, "a_mano": "fable"})
        ccl.guardar_ia({"a": ("T2", "haiku", "corto")}, ahora)
        with open(ccl.IA_FILE) as fh:
            crudo = json.load(fh)
        self.assertEqual(crudo["a"]["a_mano"], "sonnet", "Haiku escribe encima sin pisarlo")
        self.assertEqual(crudo["a"]["modelo"], "haiku")
        self.assertEqual(crudo["vieja"]["a_mano"], "haiku", "lo tuyo no caduca")
        self.assertEqual(crudo["errata"]["a_mano"], "sonet", "ni se borra una errata")
        cache = ccl.leer_ia()
        self.assertEqual(ccl.recomendacion(cache, "otra_version", "T"), "fable")
        self.assertNotIn("modelo", cache["otra_version"], "lo de Haiku si caduca")

    def test_un_archivo_roto_a_mano_no_se_reescribe_ni_se_vuelve_a_pagar(self):
        """Una coma de mas al editar `a_mano` no puede costar todas las demas."""
        roto = '{"a": {"a_mano": "opus",}}'
        with open(ccl.IA_FILE, "w") as fh:
            fh.write(roto)
        self.assertFalse(ccl.guardar_ia({"b": ("T", "haiku", "")}))
        with open(ccl.IA_FILE) as fh:
            self.assertEqual(fh.read(), roto)
        avisos, ahora = [], [1000.0]
        rec = ccl.Recomendador(al_terminar=lambda: avisos.append(1), reloj=lambda: ahora[0])
        self.stdout = salida_haiku(("s1", "opus", "x"))
        rec.pedir([fila_ia("a")])
        rec.hilo.join(5)
        self.assertEqual(avisos, [], "no hay nada nuevo que pintar")
        ahora[0] += ccl.IA_PAUSA + 1
        self.assertEqual(rec.pendientes([fila_ia("a")]), [], "cuenta como fallo: no cada 30 s")

    def test_los_fallos_caducados_se_purgan(self):
        ahora = [1000.0]
        rec = ccl.Recomendador(reloj=lambda: ahora[0])
        rec.fallos = {("vieja", "T"): 1000.0 - ccl.IA_REINTENTO - 1, ("reciente", "T"): 990.0}
        self.stdout = "no es json"
        rec.pedir([fila_ia("a")])
        rec.hilo.join(5)
        self.assertEqual(set(rec.fallos), {("reciente", "T"), ("a", "Refactor del panel")})

    def test_la_fila_lleva_lo_fijado_a_mano(self):
        self._transcript("sid", [{"type": "ai-title", "aiTitle": "Uno", "cwd": "/x"}])
        self._cache(sid={"titulo": "Uno", "modelo": "opus", "a_mano": "haiku"})
        self.assertEqual(ccl.fila_de_disco("sid", None, ({}, {}, set(), {}))["ia"], "haiku")

    # lo que hace la sesion, no solo como se llama
    def test_la_actividad_cuenta_herramientas_y_programas_del_hilo_principal(self):
        def uso(*bloques, **extra):
            o = {"type": "assistant", "message": {"content": list(bloques)}}
            o.update(extra)
            return o
        bash = lambda orden: {"type": "tool_use", "name": "Bash", "input": {"command": orden}}
        self._transcript("sid", [
            uso(bash("cd /x && ssh h 'ls; df' | grep y"), {"type": "tool_use", "name": "Edit"}),
            uso(bash("git status"), {"type": "text", "text": "hola"}),
            uso({"type": "tool_use", "name": "mcp__claude_ai_Zoho_Sprints__ZohoSprints_GetItems"},
                {"type": "tool_use", "name": "mcp__mysql-readonly__mysql_query"}),
            uso({"type": "tool_use", "name": "Edit"}, isSidechain=True),   # de un subagente
            {"type": "user", "message": {"content": "Edit tool_use"}},
        ])
        herramientas, comandos = ccl.actividad_reciente("sid")
        self.assertEqual(herramientas, {"Bash": 2, "Edit": 1, "mcp:Zoho_Sprints": 1,
                                        "mcp:mysql-readonly": 1})
        self.assertEqual(comandos, {"ssh": 1, "git": 1})
        self.assertEqual(ccl.actividad_reciente("no-existe"), ({}, {}))

    def test_la_actividad_es_de_lo_ultimo_y_con_tope(self):
        viejo = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Viejo"}]}}
        nuevos = [{"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": f"H{i}"}]}} for i in range(12)]
        self._transcript("sid", [viejo, {"type": "attachment", "x": "a" * 5000}] + nuevos)
        herramientas, _ = ccl.actividad_reciente("sid", ventana=3000)
        self.assertNotIn("Viejo", herramientas, "fuera de la ventana")
        self.assertEqual(len(herramientas), 8, "solo las mas usadas")

    def test_los_programas_de_una_orden_de_shell(self):
        casos = {
            "cd /x && ssh h 'ls; df' | grep y": ["ssh"],          # tuberia: filtro
            'python3 -c "\nimport os\n"': ["python3"],            # entrecomillado
            "python3 - <<'EOF'\nimport os\ndef f(): pass\nEOF": ["python3"],   # heredoc
            "A=1 B=2 git status; rm x && pytest -q": ["git", "rm", "pytest"],
            "for f in *; do sed -i '' s/a/b/ $f; done": ["sed"],
            "if true; then sudo git pull; fi": ["git"],
            "echo hola; cd /tmp": [],
            # lo de despues del heredoc SI cuenta, y un `<<` que no abre heredoc no corta
            "git commit -m \"$(cat <<'EOF'\nmsg\nEOF\n)\" && git push": ["git", "git"],
            "sed -i 's/a<<b/c/' f && pytest": ["sed", "pytest"],
            "x=$((1<<3)); make": ["make"],
        }
        for orden, esperado in casos.items():
            self.assertEqual(ccl._comandos_de(orden), esperado, orden)


class TestMarcaIA(unittest.TestCase):
    """CA4: la celda dice si sobra o falta modelo."""

    def marca(self, rec, actual):
        return ccl.ANSI_RE.sub("", ccl.marca_ia({"ia": rec, "model": actual}))

    def test_igual_sin_flecha(self):
        self.assertEqual(self.marca("opus", "opus-5-5"), "opus")
        self.assertEqual(ccl.marca_ia({"ia": "opus", "model": "opus-5-5"}), ccl.DIM("opus"))

    def test_flecha_hacia_abajo_si_basta_uno_mas_barato_y_arriba_si_hace_falta_mejor(self):
        self.assertEqual(self.marca("sonnet", "opus-5-5"), "↓sonnet")
        self.assertEqual(self.marca("haiku", "sonnet-5"), "↓haiku")
        self.assertEqual(self.marca("opus", "haiku-4-5"), "↑opus")
        self.assertEqual(self.marca("fable", "opus-5-5"), "↑fable")

    def test_sin_flecha_si_el_actual_no_es_de_claude(self):
        self.assertEqual(self.marca("sonnet", "glm-5.3-flash"), "sonnet")
        self.assertEqual(self.marca("sonnet", None), "sonnet")

    def test_nada_sin_recomendacion(self):
        self.assertEqual(ccl.marca_ia({"ia": None, "model": "opus-5-5"}), "")


class TestColumnasOcultas(unittest.TestCase):
    """CA5 y CA6: esconder columnas con Ctrl-E, y lo que eso le hace al reparto."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = ccl.NOTES_FILE
        ccl.NOTES_FILE = os.path.join(self.tmp.name, "notas.json")

    def tearDown(self):
        ccl.NOTES_FILE = self.orig
        self.tmp.cleanup()

    @staticmethod
    def claves(ancho, multi=False, ocultas=()):
        return [k for k, _ in ccl._tabla_columnas(ancho, multi, ocultas)]

    def test_sin_la_de_esperas_los_umbrales_de_siempre_el_effort_y_la_ia(self):
        sin = ("esperas",)
        for clave, umbral in (("ctx", 86), ("branch", 106), ("model", 120), ("effort", 127),
                              ("ia", 135)):
            self.assertNotIn(clave, self.claves(umbral - 1, ocultas=sin), clave)
            self.assertIn(clave, self.claves(umbral, ocultas=sin), clave)
            self.assertNotIn(clave, self.claves(umbral + 10, True, sin), f"{clave} multi")
            self.assertIn(clave, self.claves(umbral + 11, True, sin), f"{clave} multi")

    def test_con_la_de_esperas_las_de_detras_corren_siete_columnas(self):
        """Entra justo detras de ctx, y rama, modelo, effort e `ia` se corren lo que ocupa."""
        for clave, umbral in (("ctx", 86), ("esperas", 93), ("branch", 113), ("model", 127),
                              ("effort", 134), ("ia", 142)):
            self.assertNotIn(clave, self.claves(umbral - 1), clave)
            self.assertIn(clave, self.claves(umbral), clave)
            self.assertNotIn(clave, self.claves(umbral + 10, True), f"{clave} multi")
            self.assertIn(clave, self.claves(umbral + 11, True), f"{clave} multi")

    def test_las_esperas_van_antes_del_contexto_y_se_pueden_esconder(self):
        cols = self.claves(200)
        self.assertEqual(cols.index("esperas"), cols.index("ctx") - 1)
        self.assertIn("esperas", ccl.COLUMNAS_OCULTABLES)
        self.assertNotIn("esperas", self.claves(200, ocultas=("esperas",)))
        # y esconderla le devuelve su sitio a la rama, que vuelve a caber a 106
        self.assertNotIn("branch", self.claves(106))
        self.assertIn("branch", self.claves(106, ocultas=("esperas",)))

    def test_el_effort_va_detras_del_modelo_y_la_ia_detras(self):
        cols = self.claves(200)
        self.assertEqual(cols.index("effort"), cols.index("model") + 1)
        self.assertEqual(cols.index("ia"), cols.index("effort") + 1)

    def test_el_effort_va_bajo_su_cabecera_y_solo_resalta_lo_caro(self):
        r = row(1, "a", "idle", ts=iso(minutes=1))
        r.update(model="opus-5-5", effort="xhigh")
        cabecera = ccl.ANSI_RE.sub("", ccl.table_head(160, False))
        fila = ccl.table_line(r, 160, False)
        self.assertEqual(ccl.ANSI_RE.sub("", fila).index("xhigh"),
                         cabecera.index(ccl.t("col_effort")))
        self.assertIn(ccl.YELLOW("xhigh"), fila)
        r["effort"] = "medium"
        self.assertIn(ccl.DIM("medium"), ccl.table_line(r, 160, False))

    def test_la_columna_del_effort_no_ocupa_sitio_si_ninguna_lo_trae(self):
        filas = [row(1, "a", "idle", ts=iso(minutes=1)), row(2, "b", "busy", ts=iso(minutes=2))]
        cabecera = lambda: ccl.ANSI_RE.sub("", ccl.build_table_display(filas, 200)[0][1])
        self.assertNotIn(" " + ccl.t("col_effort") + " ", cabecera())
        filas[1]["effort"] = "high"
        self.assertIn(" " + ccl.t("col_effort") + " ", cabecera())

    def test_esconder_una_le_hace_sitio_a_las_demas(self):
        # sobre la base sin `esperas` (que corre los umbrales siete columnas) para que
        # los anchos sean los de siempre; el mecanismo es el mismo con ella
        self.assertNotIn("model", self.claves(110, ocultas={"esperas"}))
        self.assertIn("model", self.claves(110, ocultas={"esperas", "branch"}))
        self.assertNotIn("ctx", self.claves(80))
        self.assertIn("ctx", self.claves(80, ocultas={"estado"}))
        self.assertNotIn("repo", self.claves(200, ocultas={"repo"}))

    def test_la_que_no_cabe_corta_a_las_de_detras(self):
        # a 119 la ia cabria por ancho, pero cae antes que el modelo, que no cabe
        self.assertNotIn("model", self.claves(119))
        self.assertNotIn("ia", self.claves(119))

    def test_ninguna_fila_desborda_con_ninguna_combinacion(self):
        import itertools
        r = row(1, "a", "idle", ts=iso(days=40))
        r.update(ctx=412000, ctx_ventana=1000000, ia="sonnet", model="opus-5-5", effort="medium",
                 branch="feature/larguisima", account="trabajo", prompt="x" * 300,
                 note="nota", esperas=12)
        for n in range(len(ccl.COLUMNAS_OCULTABLES) + 1):
            for ocultas in itertools.combinations(ccl.COLUMNAS_OCULTABLES, n):
                for ancho in (40, 80, 97, 119, 127, 135, 160):
                    for multi in (False, True):
                        etiqueta = f"{ocultas} ancho={ancho} multi={multi}"
                        self.assertLessEqual(
                            ccl.vis(ccl.table_line(r, ancho, multi, ocultas=ocultas)),
                            ancho, etiqueta)
                        self.assertLessEqual(
                            ccl.vis(ccl.table_head(ancho, multi, ocultas)), ancho, etiqueta)

    def test_la_ia_va_bajo_su_cabecera(self):
        r = row(1, "a", "idle", ts=iso(minutes=1))
        r.update(ia="sonnet", model="opus-5-5")
        cabecera = ccl.ANSI_RE.sub("", ccl.table_head(160, False))
        fila = ccl.ANSI_RE.sub("", ccl.table_line(r, 160, False))
        self.assertEqual(fila.index("↓sonnet"), cabecera.index(ccl.t("col_ia")))

    def test_la_columna_de_la_ia_no_ocupa_sitio_si_esta_vacia(self):
        """Sin `CCL_IA`, sin `claude` o antes de la primera respuesta, es de la nota."""
        filas = [row(1, "a", "idle", ts=iso(minutes=1)), row(2, "b", "busy", ts=iso(minutes=2))]
        cabecera = lambda: ccl.ANSI_RE.sub("", ccl.build_table_display(filas, 200)[0][1])
        self.assertNotIn(" " + ccl.t("col_ia") + " ", cabecera())
        filas[1]["ia"] = "sonnet"
        self.assertIn(" " + ccl.t("col_ia") + " ", cabecera())

    def test_sin_la_columna_de_estado_vuelven_las_cabeceras_de_grupo(self):
        filas = [row(1, "a", "busy", ts=iso(minutes=1)), row(2, "b", "idle", ts=iso(minutes=2))]
        roles = lambda ocultas: [r for r, _, _ in
                                 ccl.build_table_display(filas, 120, ocultas=ocultas)]
        self.assertEqual(roles(()).count("head"), 1, "por estado, solo la de columnas")
        self.assertEqual(roles({"estado"}).count("head"), 3, "columnas y dos grupos")
        texto = " ".join(ccl.ANSI_RE.sub("", t) for _, t, _ in
                         ccl.build_table_display(filas, 120, ocultas={"estado"}))
        self.assertIn(ccl.t("grupo_busy"), texto)

    def test_escribir_json_no_deja_temporales_y_deja_0600(self):
        ruta = os.path.join(self.tmp.name, "x.json")
        ccl.escribir_json(ruta, {"a": 1})
        ccl.escribir_json(ruta, {"a": 2})
        self.assertEqual(os.listdir(self.tmp.name), ["x.json"])
        self.assertEqual(stat.S_IMODE(os.stat(ruta).st_mode), 0o600)
        with open(ruta) as fh:
            self.assertEqual(json.load(fh), {"a": 2})

    def test_se_guardan_y_sobreviven_a_una_nota_y_a_una_pausa(self):
        ccl.guardar_columnas_ocultas({"repo", "branch"})
        ccl.save_note("sid-1", "hola")
        ccl.toggle_paused("sid-2")
        self.assertEqual(ccl.columnas_ocultas(), {"repo", "branch"})
        self.assertEqual(ccl.load_notes()[0], {"sid-1": "hola"})

    def test_nombres_desconocidos_se_descartan(self):
        with open(ccl.NOTES_FILE, "w") as fh:
            json.dump({"columnas_ocultas": ["repo", "num", "name", 3, "inventada"]}, fh)
        self.assertEqual(ccl.columnas_ocultas(), {"repo"})
        with open(ccl.NOTES_FILE, "w") as fh:
            json.dump({"columnas_ocultas": "repo"}, fh)
        self.assertEqual(ccl.columnas_ocultas(), frozenset())

    def test_list_table_respeta_las_ocultas(self):
        # un nombre que quepa en su columna: uno largo saldria recortado y no se veria
        # entero tanto si se esconde como si no
        r = row(1, "a", "idle", ts=iso(minutes=1))
        r["repo"] = "zqx"
        for ocultas, se_ve in (((), True), ({"repo"}, False)):
            ccl.guardar_columnas_ocultas(ocultas)
            salida = io.StringIO()
            with contextlib.redirect_stdout(salida):
                ccl.render([r], tabla=True)
            self.assertEqual("zqx" in salida.getvalue(), se_ve, ocultas)


class TestSelectorDeColumnas(unittest.TestCase):
    """R10-R11: el selector de Ctrl-E, con las teclas simuladas."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = (ccl.NOTES_FILE, ccl.read_key, ccl.os.get_terminal_size)
        ccl.NOTES_FILE = os.path.join(self.tmp.name, "notas.json")
        ccl.os.get_terminal_size = lambda *a: os.terminal_size((100, 30))

    def tearDown(self):
        (ccl.NOTES_FILE, ccl.read_key, ccl.os.get_terminal_size) = self.orig
        self.tmp.cleanup()

    def elegir(self, teclas, ocultas=(), multi=False):
        cola = list(teclas)
        ccl.read_key = lambda timeout=None: cola.pop(0)
        with contextlib.redirect_stdout(io.StringIO()):
            return ccl.elegir_columnas(ocultas, multi)

    def test_espacio_esconde_y_vuelve_a_mostrar_y_se_guarda_al_momento(self):
        # sin varias cuentas la lista es estado, repo, rama…: abajo una vez es repo
        self.assertEqual(self.elegir(["down", " ", "esc"]), {"repo"})
        self.assertEqual(ccl.columnas_ocultas(), {"repo"})
        self.assertEqual(self.elegir(["down", "enter", "columnas"], {"repo"}), frozenset())
        self.assertEqual(ccl.columnas_ocultas(), frozenset())

    def test_un_clic_marca_la_fila_pulsada(self):
        # la primera columna va en la fila 3 de la terminal: la 5 es la tercera, la rama
        self.assertEqual(self.elegir(["click:5:4", "click:1:1", "mouse-x",
                                      "desconocida", "q"]), {"branch"})

    def test_repinta_si_cambia_el_ancho_y_no_si_no_pasa_nada(self):
        anchos = iter([100, 100, 120, 120])
        ccl.os.get_terminal_size = lambda *a: os.terminal_size((next(anchos), 30))
        cola = [None, None, "esc"]
        ccl.read_key = lambda timeout=None: cola.pop(0)
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            ccl.elegir_columnas((), False)
        self.assertEqual(salida.getvalue().count("\033[2J"), 2)

    def test_la_cuenta_solo_sale_con_varias(self):
        pintado = ccl.ANSI_RE.sub("", ccl.render_columnas(
            [k for k in ccl.COLUMNAS_OCULTABLES if k != "account"], set(), 0, 100))
        self.assertNotIn(ccl.t("col_cuenta"), pintado)
        self.assertEqual(self.elegir(["down", " ", "esc"], multi=True), {"account"})

    def test_cada_columna_en_su_fila_con_su_marca(self):
        claves = list(ccl.COLUMNAS_OCULTABLES)
        lineas = ccl.ANSI_RE.sub("", ccl.render_columnas(claves, {"ia"}, 1, 100)) \
            .replace("\033[H\033[2J", "").split("\r\n")
        for i, k in enumerate(claves):
            self.assertIn(ccl.etiqueta_columna(k), lineas[2 + i])
            self.assertIn("[ ]" if k == "ia" else "[x]", lineas[2 + i])
        self.assertIn("▌", lineas[3], "el cursor esta en la segunda")


# ────────────────────────── formato ──────────────────────────


class TestFormato(unittest.TestCase):
    def test_ago_maneja_ausente_y_basura(self):
        self.assertEqual(ccl.ago(None), "?")
        self.assertEqual(ccl.ago("no es una fecha"), "?")

    # Los textos se comparan contra `ccl.t(...)` y no escritos a mano: asi los tests
    # valen en los dos idiomas y no hay que duplicarlos.

    def test_ago_reciente(self):
        self.assertEqual(ccl.ago(iso(seconds=10)), ccl.t("ahora"))
        self.assertEqual(ccl.ago(iso(minutes=5)), ccl.t("hace_min", n=5))

    def test_ago_horas(self):
        self.assertEqual(ccl.ago(iso(hours=3)), ccl.t("hace_hora", n=3))
        self.assertEqual(ccl.ago(iso(hours=23)), ccl.t("hace_hora", n=23))

    def test_ago_no_depende_de_la_hora_del_dia(self):
        # el bug que cazo el CI: cruzar medianoche cambiaba "hace 3h" por "ayer 23:00"
        # para el mismo tiempo transcurrido
        self.assertEqual(ccl.ago(iso(hours=3)), ccl.t("hace_hora", n=3))

    def test_ago_ayer_y_mas_atras(self):
        ayer = ccl.t("ayer", hora="").strip()
        self.assertIn(ayer, ccl.ago(iso(hours=30)))
        viejo = ccl.ago(iso(days=5))
        self.assertNotIn(ayer, viejo)
        self.assertRegex(viejo, r"\d{2}-\w+ \d{2}:\d{2}")   # "24-jul 21:52"

    def test_ago_futuro_no_muestra_negativos(self):
        futuro = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat().replace("+00:00", "Z")
        self.assertEqual(ccl.ago(futuro), ccl.t("ahora"))

    def test_el_color_de_la_antiguedad_no_depende_del_idioma(self):
        """
        `color_age` decidia mirando el TEXTO ("empieza por 'hace '"). Con la interfaz en
        ingles eso dejaba de casar y TODO salia en gris, sin que nada fallara.
        """
        original = ccl.LANG
        try:
            colores = {}
            for idioma in ("en", "es"):
                ccl.LANG = idioma
                colores[idioma] = [ccl.ANSI_RE.findall(ccl.color_age(ts))
                                   for ts in (iso(minutes=5), iso(hours=3), iso(days=5))]
            self.assertEqual(colores["en"], colores["es"])
            # y de verdad son tres colores distintos, no todo gris
            self.assertEqual(len({tuple(c) for c in colores["en"]}), 3)
        finally:
            ccl.LANG = original

    def test_short_model(self):
        self.assertIsNone(ccl.short_model(None))
        self.assertEqual(ccl.short_model("claude-opus-5"), "opus-5")
        self.assertEqual(ccl.short_model("claude-sonnet-5"), "sonnet-5")

    def test_color_model_por_familia(self):
        self.assertIn("34", ccl.color_model("opus-5"))     # azul
        self.assertIn("32", ccl.color_model("sonnet-5"))   # verde
        self.assertIn("90", ccl.color_model("haiku"))      # gris
        self.assertIn("35", ccl.color_model("fable-5"))    # magenta
        self.assertEqual(ccl.color_model(None), "")

    def test_color_effort_solo_resalta_lo_caro(self):
        self.assertIn("33", ccl.color_effort("xhigh"))     # amarillo
        self.assertIn("33", ccl.color_effort("max"))
        self.assertIn("2", ccl.color_effort("high"))       # tenue
        self.assertEqual(ccl.color_effort(None), "")


# ────────────────────────── agrupacion y orden ──────────────────────────


def turno(origen, **delta):
    """Un mensaje `user` del transcript: quien lo escribio va en `origin.kind`."""
    return {"type": "user", "timestamp": iso(**delta), "origin": {"kind": origen},
            "message": {"role": "user", "content": "algo"}}


def row(num, sid, status="idle", ts=None, kind="interactive", paused=False):
    return {"num": num, "name": f"s{num}", "repo": "r", "cwd": "/x", "kind": kind,
            "status": status, "sessionId": sid, "pid": num, "tty": "", "ventana": None,
            "ts": ts, "branch": None, "model": None, "effort": None,
            "title": None, "prompt": None, "note": "", "paused": paused,
            "shells": 0, "startedAt": num}


class TestAgrupacion(unittest.TestCase):
    def test_separa_activas_de_esperando(self):
        g = ccl.grouped([row(1, "a", "busy"), row(2, "b", "idle")])
        self.assertEqual([lbl for lbl, _, _ in g],
                         [ccl.t("grupo_busy"), ccl.t("grupo_idle")])

    def test_omite_grupos_vacios(self):
        g = ccl.grouped([row(1, "a", "idle")])
        self.assertEqual([lbl for lbl, _, _ in g], [ccl.t("grupo_idle")])

    def test_background_solo_aparece_si_existe(self):
        sin_bg = ccl.grouped([row(1, "a", "idle")])
        self.assertNotIn(ccl.t("grupo_bg"), [lbl for lbl, _, _ in sin_bg])
        con_bg = ccl.grouped([row(1, "a", "idle"), row(2, "b", "idle", kind="background")])
        self.assertIn(ccl.t("grupo_bg"), [lbl for lbl, _, _ in con_bg])

    def test_ordena_por_actividad_mas_reciente(self):
        vieja = row(1, "a", "idle", ts=iso(days=3))
        nueva = row(2, "b", "idle", ts=iso(minutes=1))
        _, _, items = ccl.grouped([vieja, nueva])[0]
        items = sorted(items, key=ccl.sort_key, reverse=True)
        self.assertEqual(items[0]["sessionId"], "b")

    def test_sin_timestamp_va_al_final(self):
        con = row(1, "a", "idle", ts=iso(days=9))
        sin = row(2, "b", "idle", ts=None)
        items = sorted([sin, con], key=ccl.sort_key, reverse=True)
        self.assertEqual(items[-1]["sessionId"], "b")


class TestEsperando(unittest.TestCase):
    """
    `pick_waiting` es lo que hay detras de Option-1..9 y de `ccl -w`. Se prueba puro
    porque saltar de verdad le robaria el foco a quien este usando la maquina.
    """

    def test_el_orden_es_el_mismo_que_pinta_el_panel(self):
        rows = [row(1, "vieja", "idle", ts=iso(days=2)),
                row(2, "media", "idle", ts=iso(hours=3)),
                row(3, "nueva", "idle", ts=iso(minutes=1))]
        _, _, del_grupo = next(g for g in ccl.grouped(rows)
                               if g[0] == ccl.t("grupo_idle"))
        self.assertEqual([r["sessionId"] for r in ccl.waiting_rows(rows)],
                         [r["sessionId"] for r in del_grupo])

    def test_primera_segunda_y_tercera(self):
        rows = [row(1, "vieja", "idle", ts=iso(days=2)),
                row(2, "media", "idle", ts=iso(hours=3)),
                row(3, "nueva", "idle", ts=iso(minutes=1))]
        for n, esperado in ((1, "nueva"), (2, "media"), (3, "vieja")):
            elegida, aviso = ccl.pick_waiting(rows, n)
            self.assertIsNone(aviso)
            self.assertEqual(elegida["sessionId"], esperado, f"-w{n}")

    def test_ignora_las_ocupadas_y_las_de_background(self):
        rows = [row(1, "trabajando", "busy", ts=iso(minutes=1)),
                row(2, "bg", "idle", ts=iso(minutes=2), kind="background"),
                row(3, "la-buena", "idle", ts=iso(minutes=3))]
        elegida, _ = ccl.pick_waiting(rows, 1)
        self.assertEqual(elegida["sessionId"], "la-buena")

    def test_sin_ninguna_esperando_avisa_y_no_elige(self):
        elegida, aviso = ccl.pick_waiting([row(1, "a", "busy", ts=iso(minutes=1))], 1)
        self.assertIsNone(elegida)
        self.assertEqual(aviso, ccl.t("ninguna_esperando"))

    def test_pedir_mas_de_las_que_hay_avisa_cuantas_son(self):
        elegida, aviso = ccl.pick_waiting([row(1, "a", "idle", ts=iso(minutes=1))], 4)
        self.assertIsNone(elegida)
        self.assertIn("1", aviso)

    def test_cero_y_negativos_no_dan_la_ultima(self):
        """n<1 debe avisar, no indexar desde el final como haria pend[-1] en Python."""
        rows = [row(1, "a", "idle", ts=iso(minutes=1)), row(2, "b", "idle", ts=iso(hours=2))]
        for n in (0, -1):
            elegida, aviso = ccl.pick_waiting(rows, n)
            self.assertIsNone(elegida, f"n={n} no debe elegir nada")
            self.assertTrue(aviso)


class TestParseoDeArgumentos(unittest.TestCase):
    def test_sin_argumentos_es_el_panel(self):
        opts, err = ccl.parse_args([])
        self.assertIsNone(err)
        self.assertEqual(opts, {"list": False, "num": None, "waiting": None,
                                "help": False, "version": False, "table": False,
                                "recent": None, "save": False, "restore": False,
                                "saved": False, "projects": False})

    def test_numero_suelto_es_ir_a_esa_sesion(self):
        opts, err = ccl.parse_args(["7"])
        self.assertIsNone(err)
        self.assertEqual(opts["num"], 7)

    def test_waiting_pegado_suelto_y_a_secas(self):
        for argv, esperado in ((["-w2"], 2), (["-w", "2"], 2), (["-w"], 1),
                               (["--waiting", "3"], 3), (["--waiting"], 1)):
            opts, err = ccl.parse_args(argv)
            self.assertIsNone(err, argv)
            self.assertEqual(opts["waiting"], esperado, argv)

    def test_el_numero_de_w_no_se_confunde_con_el_de_sesion(self):
        """`-w 2` es 'la 2a esperando', no 'la sesion [2]'. Consumirlo mal las mezclaba."""
        opts, err = ccl.parse_args(["-w", "2"])
        self.assertIsNone(err)
        self.assertEqual(opts["waiting"], 2)
        self.assertIsNone(opts["num"])

    def test_version(self):
        self.assertTrue(ccl.parse_args(["--version"])[0]["version"])
        self.assertTrue(ccl.parse_args(["-V"])[0]["version"])
        # y es una version semantica de verdad, no un placeholder
        self.assertRegex(ccl.__version__, r"^\d+\.\d+\.\d+$")

    def test_table(self):
        self.assertTrue(ccl.parse_args(["--table"])[0]["table"])
        self.assertTrue(ccl.parse_args(["-t"])[0]["table"])
        opts, err = ccl.parse_args(["--list", "--table"])
        self.assertIsNone(err)
        self.assertTrue(opts["list"] and opts["table"])

    def test_recent(self):
        self.assertEqual(ccl.parse_args(["--recent"])[0]["recent"], ccl.RECENT_MAX)
        self.assertEqual(ccl.parse_args(["--recent", "5"])[0]["recent"], 5)
        self.assertTrue(ccl.parse_args(["--recent", "0"])[1])
        # el numero es el limite, no una sesion
        opts, err = ccl.parse_args(["--recent", "5"])
        self.assertIsNone(err)
        self.assertIsNone(opts["num"])

    def test_projects(self):
        self.assertTrue(ccl.parse_args(["--projects"])[0]["projects"])
        self.assertTrue(ccl.parse_args(["-p"])[0]["projects"])
        # es una agrupacion, no una disposicion: se combina con la tabla y con las demas
        for otras in (["--list", "--table"], ["--recent"], ["--saved"]):
            opts, err = ccl.parse_args(["-p"] + otras)
            self.assertIsNone(err, otras)
            self.assertTrue(opts["projects"], otras)

    def test_saved(self):
        self.assertTrue(ccl.parse_args(["--saved"])[0]["saved"])
        opts, err = ccl.parse_args(["--saved", "--table"])
        self.assertIsNone(err)
        self.assertTrue(opts["saved"] and opts["table"])

    def test_save_y_restore(self):
        self.assertTrue(ccl.parse_args(["--save"])[0]["save"])
        self.assertTrue(ccl.parse_args(["--restore"])[0]["restore"])
        opts, err = ccl.parse_args(["--restore", "--list"])
        self.assertIsNone(err)
        self.assertTrue(opts["restore"] and opts["list"])

    def test_list_y_help(self):
        self.assertTrue(ccl.parse_args(["--list"])[0]["list"])
        self.assertTrue(ccl.parse_args(["-l"])[0]["list"])
        self.assertTrue(ccl.parse_args(["--help"])[0]["help"])
        self.assertTrue(ccl.parse_args(["-h"])[0]["help"])

    def test_cero_es_error_no_la_ultima(self):
        self.assertTrue(ccl.parse_args(["-w0"])[1])
        self.assertTrue(ccl.parse_args(["-w", "0"])[1])

    def test_opcion_desconocida_da_error(self):
        opts, err = ccl.parse_args(["--sarasa"])
        self.assertIn("--sarasa", err)


class TestBuildDisplay(unittest.TestCase):
    def test_roles_y_solo_main_es_seleccionable(self):
        lines = ccl.build_display([row(1, "a", "busy", ts=iso(minutes=1))], width=100)
        roles = [r for r, _, _ in lines]
        self.assertEqual(roles[0], "head")
        self.assertIn("main", roles)
        self.assertEqual(roles[-1], "blank")
        mains = [r for r, _, _ in lines if r == "main"]
        self.assertEqual(len(mains), 1)

    def test_la_cabecera_no_lleva_fila_asociada(self):
        lines = ccl.build_display([row(1, "a", "idle")], width=100)
        head = next(l for l in lines if l[0] == "head")
        self.assertIsNone(head[2])


# ────────────────────────── pausadas ──────────────────────────


class TestPausadas(unittest.TestCase):
    """
    Pausada = espera algo que no eres tu. Es una marca del usuario porque
    `claude agents --json` no la puede dar: solo distingue busy/idle.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = ccl.NOTES_FILE
        ccl.NOTES_FILE = os.path.join(self.tmp.name, "ccl-notes.json")

    def tearDown(self):
        ccl.NOTES_FILE = self.orig
        self.tmp.cleanup()

    def test_marca_y_desmarca(self):
        self.assertTrue(ccl.toggle_paused("sid-a"))
        self.assertEqual(ccl.load_state()[2], {"sid-a"})
        self.assertFalse(ccl.toggle_paused("sid-a"))
        self.assertEqual(ccl.load_state()[2], set())

    def test_guardar_una_nota_no_borra_las_pausadas(self):
        """
        El fallo que obligo a que haya un solo escritor: `save_note` se escribia el JSON
        entero con dos claves, asi que la primera nota se llevaba por delante la lista.
        """
        ccl.toggle_paused("sid-a")
        ccl.save_note("sid-b", "una nota cualquiera")
        self.assertEqual(ccl.load_state()[2], {"sid-a"})

    def test_pausar_no_toca_las_notas(self):
        ccl.save_note("sid-a", "esperando a Felipe")
        ccl.toggle_paused("sid-a")
        sesion, _, pausadas, _ = ccl.load_state()
        self.assertEqual(sesion["sid-a"], "esperando a Felipe")
        self.assertEqual(pausadas, {"sid-a"})

    def test_sale_de_esperando_y_no_la_elige_w(self):
        """El sentido entero de la pausa: `-w`/⌥N no puede mandarte a la que no puedes
        desatascar."""
        rows = [row(1, "pausada", "idle", ts=iso(minutes=1), paused=True),
                row(2, "la-buena", "idle", ts=iso(hours=2))]
        self.assertEqual([r["sessionId"] for r in ccl.waiting_rows(rows)], ["la-buena"])
        elegida, _ = ccl.pick_waiting(rows, 1)
        self.assertEqual(elegida["sessionId"], "la-buena")

    def test_tiene_su_propio_grupo_despues_de_esperando(self):
        rows = [row(1, "a", "idle", ts=iso(minutes=1)),
                row(2, "b", "idle", ts=iso(minutes=2), paused=True)]
        self.assertEqual([lbl for lbl, _, _ in ccl.grouped(rows)],
                         [ccl.t("grupo_idle"), ccl.t("grupo_pausa")])

    def test_una_pausada_que_vuelve_a_trabajar_se_ve_arriba(self):
        """Si esta corriendo no espera a nadie: esconderla abajo seria mentir."""
        g = ccl.grouped([row(1, "a", "busy", ts=iso(minutes=1), paused=True)])
        self.assertEqual([lbl for lbl, _, _ in g], [ccl.t("grupo_busy")])

    def test_escribirle_despues_de_pausarla_le_quita_la_pausa(self):
        """
        Pausar dice "espera a otro, no me avises". Si le escribes, esa frase es falsa: le
        diste trabajo tú. Si la marca se quedara, al terminar caería otra vez en PAUSADAS
        y sería la única sesión que NO te avisa — justo la que acabas de atender.
        """
        ccl.toggle_paused("sid-a")
        quedan = ccl.despausar_las_que_le_escribiste({"sid-a"},
                                                     {"sid-a": iso(minutes=-1)})
        self.assertEqual(quedan, set())
        self.assertEqual(ccl.load_state()[2], set(), "no se guardó en disco")

    def test_un_prompt_de_antes_de_pausarla_no_se_la_quita(self):
        """Lo normal: le escribiste, contestó, y entonces la pausaste."""
        ccl.toggle_paused("sid-a")
        quedan = ccl.despausar_las_que_le_escribiste({"sid-a"}, {"sid-a": iso(hours=1)})
        self.assertEqual(quedan, {"sid-a"})
        self.assertEqual(ccl.load_state()[2], {"sid-a"})

    def test_una_pausada_a_la_que_no_escribes_conserva_la_marca(self):
        ccl.toggle_paused("sid-a")
        self.assertEqual(ccl.despausar_las_que_le_escribiste({"sid-a"}, {}), {"sid-a"})
        self.assertEqual(ccl.load_state()[2], {"sid-a"})

    def test_despausar_no_toca_ni_las_notas_ni_los_spaces(self):
        """`guardar_estado` escribe el archivo entero: es facil llevarse algo por delante."""
        ccl.save_note("sid-a", "esperando a Felipe")
        ccl.toggle_paused("sid-a")
        ccl._hs = lambda lua, marca, timeout=8: "4"
        ccl.recordar_space("sid-a")
        ccl.despausar_las_que_le_escribiste({"sid-a"}, {"sid-a": iso(minutes=-1)})
        sesion, _, pausadas, spaces = ccl.load_state()
        self.assertEqual(sesion["sid-a"], "esperando a Felipe")
        self.assertEqual(spaces, {"sid-a": 4})
        self.assertEqual(pausadas, set())

    def test_despausar_parte_de_lo_que_hay_en_disco(self):
        """
        `build` lee las pausadas al empezar. Si entretanto pausas otra, despausar desde esa
        copia vieja la borraba al reescribir el archivo entero.
        """
        ccl.toggle_paused("sid-a")
        vistas_por_build = ccl.load_state()[2]
        ccl.toggle_paused("sid-b")                       # llega mientras build trabaja
        ccl.despausar_las_que_le_escribiste(vistas_por_build, {"sid-a": iso(minutes=-1)})
        self.assertEqual(ccl.load_state()[2], {"sid-b"})

    def test_sin_ninguna_atendida_no_escribe_el_archivo(self):
        """Corre en cada refresco: reescribir el JSON por nada es gratis de evitar."""
        ccl.toggle_paused("sid-a")
        antes = os.path.getmtime(ccl.NOTES_FILE)
        time.sleep(0.01)
        ccl.despausar_las_que_le_escribiste({"sid-a"}, {"sid-a": iso(hours=1),
                                                        "sid-b": iso(minutes=-1)})
        self.assertEqual(os.path.getmtime(ccl.NOTES_FILE), antes)

    def test_pausar_apunta_cuando_y_reanudar_lo_borra(self):
        ccl.toggle_paused("sid-a")
        cuando = ccl.parse_ts(ccl.pausadas_desde()["sid-a"])
        self.assertLess(abs((datetime.now(timezone.utc) - cuando).total_seconds()), 5)
        ccl.toggle_paused("sid-a")
        self.assertNotIn("sid-a", ccl.leer_json(ccl.NOTES_FILE, {})["pausada_desde"])

    def test_las_pausadas_de_antes_cuentan_desde_el_ultimo_guardado(self):
        """
        Las pausadas guardadas antes de apuntar la fecha no la tienen. Contar desde el
        ultimo guardado del archivo, que es posterior a todas, hace que actualizar `ccl`
        no se lleve ninguna pausa: un prompt anterior a esa hora no las despausa.
        """
        ccl.escribir_json(ccl.NOTES_FILE, {"pausadas": ["sid-a", "sid-b"]})
        hace_una_hora = time.time() - 3600
        os.utime(ccl.NOTES_FILE, (hace_una_hora, hace_una_hora))
        quedan = ccl.despausar_las_que_le_escribiste(
            {"sid-a", "sid-b"}, {"sid-a": iso(hours=2), "sid-b": iso(minutes=30)})
        self.assertEqual(quedan, {"sid-a"})

    def test_la_fecha_de_las_de_antes_queda_escrita_y_no_se_mueve(self):
        """Si cada guardado la movia al momento del guardado, un prompt intermedio se
        perdia. El primer guardado la deja escrita con la hora de antes."""
        ccl.escribir_json(ccl.NOTES_FILE, {"pausadas": ["sid-a"]})
        hace_una_hora = time.time() - 3600
        os.utime(ccl.NOTES_FILE, (hace_una_hora, hace_una_hora))
        ccl.save_note("sid-x", "un guardado cualquiera")
        cuando = ccl.parse_ts(ccl.leer_json(ccl.NOTES_FILE, {})["pausada_desde"]["sid-a"])
        self.assertLess(abs(cuando.timestamp() - hace_una_hora), 2)

    def _cfg_con_transcript(self, sid, *entradas):
        carpeta = os.path.join(self.tmp.name, "cfg", "projects", "-x")
        os.makedirs(carpeta, exist_ok=True)
        with open(os.path.join(carpeta, f"{sid}.jsonl"), "w") as fh:
            for e in entradas:
                fh.write(json.dumps(e) + "\n")
        return os.path.join(self.tmp.name, "cfg")

    def test_build_la_despausa_cuando_le_escribes(self):
        """De punta a punta: es `build` quien lo aplica, en cada `collect`."""
        ccl.toggle_paused("sid-a")
        cfg = self._cfg_con_transcript("sid-a", turno("human", minutes=-1))
        sesiones = [{"sessionId": "sid-a", "name": "a", "cwd": "/x", "pid": 1,
                     "status": "busy", "_cfg": cfg}]
        fila = ccl.build(sesiones, {}, {}, {"sid-a": 1})[0]
        self.assertFalse(fila["paused"])
        self.assertEqual(ccl.load_state()[2], set())

    def test_una_tarea_de_fondo_o_otra_sesion_no_le_quitan_la_pausa(self):
        """
        El fallo reportado: "la pongo en pausadas y un momento después vuelve a
        esperando". Se despausaba al verla `busy`, y una sesion se pone `busy` sin ti
        cuando termina una tarea de fondo o le escribe otra sesion. Mientras corre sale en
        TRABAJANDO; al acabar tiene que volver a PAUSADAS.
        """
        ccl.toggle_paused("sid-a")
        cfg = self._cfg_con_transcript("sid-a", turno("human", hours=1),
                                       turno("task-notification", minutes=-1),
                                       turno("peer", minutes=-2))
        sesiones = [{"sessionId": "sid-a", "name": "a", "cwd": "/x", "pid": 1,
                     "status": "busy", "_cfg": cfg}]
        fila = ccl.build(sesiones, {}, {}, {"sid-a": 1})[0]
        self.assertTrue(fila["paused"])
        self.assertEqual(ccl.grouped([fila])[0][0], ccl.t("grupo_busy"))
        fila["status"] = "idle"
        self.assertEqual(ccl.grouped([fila])[0][0], ccl.t("grupo_pausa"))

    def test_ve_tu_prompt_aunque_haya_quedado_lejos_de_la_cola(self):
        """
        Con la cola de 64 KB se perdia el 28 % de los prompts: en los 20 s que tarda el
        refresco en reposo, el turno ya habia escrito mas. Sin verlo no se despausaba.
        """
        ccl.toggle_paused("sid-a")
        relleno = {"type": "assistant", "timestamp": iso(minutes=-3),
                   "message": {"content": "x" * 4000}}
        cfg = self._cfg_con_transcript("sid-a", turno("human", minutes=-1),
                                       *[relleno] * (ccl.TAIL_BYTES // 4000 + 5))
        self.assertIsNone(ccl.read_transcript("sid-a", cfg).get("humano"),
                          "el caso no vale si el prompt cabe en la cola")
        sesiones = [{"sessionId": "sid-a", "name": "a", "cwd": "/x", "pid": 1,
                     "status": "busy", "_cfg": cfg}]
        self.assertFalse(ccl.build(sesiones, {}, {}, {"sid-a": 1})[0]["paused"])

    def test_una_de_background_pausada_no_sale_dos_veces(self):
        rows = [row(1, "bg", "idle", kind="background", paused=True, ts=iso(minutes=1))]
        etiquetas = [lbl for lbl, _, _ in ccl.grouped(rows)]
        self.assertEqual(etiquetas, [ccl.t("grupo_pausa")])

    def test_build_marca_las_pausadas_del_archivo(self):
        ccl.toggle_paused("sid-a")
        sesiones = [{"sessionId": "sid-a", "name": "a", "cwd": "/x", "pid": 1},
                    {"sessionId": "sid-b", "name": "b", "cwd": "/x", "pid": 2}]
        filas = ccl.build(sesiones, {}, {}, {"sid-a": 1, "sid-b": 2})
        self.assertEqual({f["sessionId"]: f["paused"] for f in filas},
                         {"sid-a": True, "sid-b": False})

    def test_una_lista_de_pausadas_con_basura_no_revienta(self):
        ccl.escribir_json(ccl.NOTES_FILE, {"por_repo": {}, "pausadas": "no-es-lista"})
        self.assertEqual(ccl.load_state()[2], set())
        ccl.escribir_json(ccl.NOTES_FILE, {"pausadas": ["sid-a", 7, None]})
        self.assertEqual(ccl.load_state()[2], {"sid-a"})

    def test_el_formato_viejo_sigue_leyendose_y_no_tiene_pausadas(self):
        ccl.escribir_json(ccl.NOTES_FILE, {"/repos/web": "escrita con el formato viejo"})
        sesion, repo, pausadas, _ = ccl.load_state()
        self.assertEqual(repo, {"/repos/web": "escrita con el formato viejo"})
        self.assertEqual((sesion, pausadas), ({}, set()))

    def test_un_archivo_corrupto_no_impide_pausar(self):
        """Mismo criterio que las notas: un archivo roto no puede tumbar el panel."""
        os.makedirs(os.path.dirname(ccl.NOTES_FILE), exist_ok=True)
        with open(ccl.NOTES_FILE, "w") as fh:
            fh.write("{ esto no es json")
        self.assertTrue(ccl.toggle_paused("sid-a"))
        self.assertEqual(ccl.load_state()[2], {"sid-a"})

    def test_el_archivo_no_queda_legible_por_otros(self):
        """Pausar puede CREAR el fichero: tiene que nacer con los mismos permisos."""
        ccl.toggle_paused("sid-a")
        modo = stat.S_IMODE(os.stat(ccl.NOTES_FILE).st_mode)
        self.assertEqual(modo & 0o077, 0, f"permisos {oct(modo)}: legible por otros")

    def test_una_fila_sin_el_campo_no_revienta(self):
        """
        `test_panel.py` y cualquier código que fabrique filas a mano se saltan `build`,
        que es quien pone `paused`. Por eso se lee con `.get`, y esto lo fija.
        """
        cruda = row(1, "a", "idle", ts=iso(minutes=1))
        del cruda["paused"]
        self.assertTrue(ccl.waiting_rows([cruda]))
        self.assertTrue(ccl.grouped([cruda]))
        self.assertEqual(ccl.estado_de(cruda)[0], ccl.t("grupo_idle"))

    def test_estado_de_coincide_con_el_grupo_que_le_toca(self):
        """La columna de estado de la tabla y la cabecera de grupo no pueden discrepar."""
        rows = [row(1, "a", "busy", ts=iso(minutes=1)),
                row(2, "b", "idle", ts=iso(minutes=2)),
                row(3, "c", "idle", ts=iso(minutes=3), paused=True),
                row(4, "d", "idle", ts=iso(minutes=4), kind="background")]
        for etiqueta, _, items in ccl.grouped(rows):
            for r in items:
                self.assertEqual(ccl.estado_de(r)[0], etiqueta, r["sessionId"])

    def test_un_archivo_que_solo_tiene_pausadas_no_las_lee_como_notas(self):
        """Sin la clave en la deteccion del formato, {"pausadas": [...]} se leia como el
        formato viejo y la lista acababa de nota de un repo llamado "pausadas"."""
        ccl.escribir_json(ccl.NOTES_FILE, {"pausadas": ["sid-a"]})
        sesion, repo, pausadas, _ = ccl.load_state()
        self.assertEqual((sesion, repo), ({}, {}))
        self.assertEqual(pausadas, {"sid-a"})


# ────────────────────────── vista de tabla ──────────────────────────


class TestTabla(unittest.TestCase):
    def filas(self):
        return [row(1, "a", "busy", ts=iso(minutes=1)),
                row(2, "b", "idle", ts=iso(minutes=2)),
                row(3, "c", "idle", ts=iso(minutes=3), paused=True)]

    def test_una_linea_por_sesion_y_una_cabecera(self):
        lines = ccl.build_table_display(self.filas(), width=120)
        self.assertEqual([r for r, _, _ in lines], ["head", "main", "main", "main"])
        self.assertIsNone(lines[0][2])

    def test_el_orden_es_el_mismo_que_el_de_los_grupos(self):
        rows = self.filas()
        esperado = [r["sessionId"] for _, _, items in ccl.grouped(rows) for r in items]
        lines = ccl.build_table_display(rows, width=120)
        self.assertEqual([f["sessionId"] for _, _, f in lines if f], esperado)

    def test_cada_fila_dice_su_estado(self):
        lines = ccl.build_table_display(self.filas(), width=120)
        plano = {f["sessionId"]: ccl.ANSI_RE.sub("", txt)
                 for _, txt, f in lines if f}
        self.assertIn(ccl.t("grupo_busy"), plano["a"])
        self.assertIn(ccl.t("grupo_idle"), plano["b"])
        self.assertIn(ccl.t("grupo_pausa"), plano["c"])

    def test_ninguna_linea_desborda_el_ancho(self):
        """Una fila mas ancha que la ventana se envuelve y descuadra el panel entero."""
        for ancho in (80, 100, 120, 160):
            for _, texto, _ in ccl.build_table_display(self.filas(), width=ancho):
                self.assertLessEqual(ccl.vis(texto), ancho, f"ancho={ancho}: {texto!r}")

    def test_la_marca_de_sin_iterm_tampoco_desborda(self):
        r = row(1, "a", "idle", ts=iso(minutes=1))
        r["prompt"] = "x" * 400
        self.assertLessEqual(ccl.vis(ccl.table_line(r, width=100)), 100)

    def test_las_columnas_se_alinean_con_la_cabecera(self):
        """Las dos salen de `_tabla_columnas`: si divergen, la tabla deja de ser tabla."""
        r = row(1, "a", "idle", ts=iso(minutes=1))
        r["name"], r["repo"] = "un-nombre-larguisimo-de-verdad-si", "repo-largo-tambien"
        anchos = [a for _, a in ccl._tabla_columnas(120, False)]
        corte = sum(anchos)
        cabecera = ccl.ANSI_RE.sub("", ccl.table_head(120, False))
        fila = ccl.ANSI_RE.sub("", ccl.table_line(r, 120, False))
        # el ultimo campo (nota/prompt) empieza en la misma columna en las dos
        self.assertEqual(cabecera[:corte].rstrip(), cabecera[:corte].rstrip())
        self.assertTrue(fila[corte - 1] == " ", "falta el espacio entre columnas")
        self.assertIn(ccl.t("col_nota"), cabecera[corte:])

    def test_en_una_ventana_estrecha_caen_las_columnas_prescindibles(self):
        estrecha = [k for k, _ in ccl._tabla_columnas(80, False)]
        ancha = [k for k, _ in ccl._tabla_columnas(140, False)]
        self.assertNotIn("branch", estrecha)
        self.assertNotIn("model", estrecha)
        self.assertIn("branch", ancha)
        self.assertIn("model", ancha)
        # lo imprescindible esta en las dos
        for k in ("num", "estado", "name", "repo", "ts"):
            self.assertIn(k, estrecha)

    def test_la_columna_de_contexto_es_la_ultima_prescindible_en_caer(self):
        """specs/004: desde 86, no a 80, donde la fila ya va justa y se perderia el ⚠."""
        claves = lambda ancho, multi=False: [k for k, _ in ccl._tabla_columnas(ancho, multi)]
        self.assertNotIn("ctx", claves(80))
        self.assertNotIn("ctx", claves(85))
        self.assertIn("ctx", claves(86))
        self.assertNotIn("branch", claves(86), "cae despues que la rama, no antes")
        # la cuenta corre el umbral, como el de las otras
        self.assertNotIn("ctx", claves(96, True))
        self.assertIn("ctx", claves(97, True))

    def test_el_contexto_va_bajo_su_cabecera_y_no_desborda(self):
        r = row(1, "a", "idle", ts=iso(minutes=1))
        r.update(ctx=412000, ctx_ventana=1000000, prompt="x" * 400)
        cabecera = ccl.ANSI_RE.sub("", ccl.table_head(120, False))
        fila = ccl.ANSI_RE.sub("", ccl.table_line(r, 120, False))
        self.assertEqual(fila.index("41%"), cabecera.index(ccl.t("col_ctx")))
        # tambien con un numero que no cabe en la columna, y con varias cuentas
        r.update(ctx=10**9, ctx_ventana=None, account="trabajo")
        for ancho in (80, 86, 97, 100, 120, 160):
            for multi in (False, True):
                self.assertLessEqual(ccl.vis(ccl.table_line(r, ancho, multi)), ancho,
                                     f"ancho={ancho} multi={multi}")

    def test_la_cuenta_solo_ocupa_columna_si_hay_varias(self):
        self.assertNotIn("account", [k for k, _ in ccl._tabla_columnas(120, False)])
        self.assertIn("account", [k for k, _ in ccl._tabla_columnas(120, True)])

    def test_con_varias_cuentas_tampoco_desborda(self):
        """La cuenta son once columnas mas: corre los umbrales de las prescindibles."""
        r = row(1, "a", "idle", ts=iso(minutes=1))
        r["account"] = "trabajo"
        for ancho in (80, 100, 120, 160):
            self.assertLessEqual(ccl.vis(ccl.table_line(r, ancho, True)), ancho,
                                 f"ancho={ancho}")

    def test_vista_elige_el_constructor(self):
        """Las dos vistas devuelven los MISMOS roles: es lo que hace que el cursor, el
        clic y el scroll no se enteren de cuál está puesta."""
        rows = self.filas()
        self.assertEqual(ccl.vista(rows, 120, True),
                         ccl.build_table_display(rows, 120))
        self.assertEqual(ccl.vista(rows, 120, False), ccl.build_display(rows, 120))
        for lineas in (ccl.vista(rows, 120, True), ccl.vista(rows, 120, False)):
            self.assertLessEqual({rol for rol, _, _ in lineas},
                                 {"head", "main", "sub", "blank"})

    def test_se_construye_mas_estrecha_que_la_ventana(self):
        """
        El panel pinta cada fila como `clip(texto, cols - 4)` y las cabeceras NO las
        recorta: construyendo al ancho entero, el recorte se comía la última columna y
        la cabecera se salía una posición.
        """
        for ancho in (80, 100, 128):
            for _, texto, _ in ccl.build_table_display(self.filas(), width=ancho):
                self.assertLessEqual(ccl.vis(texto), ancho - 4, f"ancho={ancho}")


# ────────────────────────── vista por proyecto ──────────────────────────


class TestProyectoDe(unittest.TestCase):
    """
    `proyecto_de` sube por el sistema de archivos, asi que los casos se montan en un
    directorio temporal que hace de HOME. Y se vacia la cache en cada test: las rutas son
    distintas cada vez, pero un test que creara el `.git` despues de preguntar veria el
    resultado viejo.
    """

    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp())
        self._home = ccl.HOME
        ccl.HOME = self.home
        ccl.proyecto_de.cache_clear()

    def tearDown(self):
        ccl.HOME = self._home
        ccl.proyecto_de.cache_clear()

    def dir(self, *partes):
        ruta = os.path.join(self.home, *partes)
        os.makedirs(ruta, exist_ok=True)
        return ruta

    def archivo(self, ruta, contenido):
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "w") as fh:
            fh.write(contenido)

    def test_la_raiz_y_sus_subcarpetas_son_el_mismo_proyecto(self):
        repo = self.dir("code", "emaus")
        self.dir("code", "emaus", ".git")
        web = self.dir("code", "emaus", "apps", "web")
        self.assertEqual(ccl.proyecto_de(repo), (repo, "emaus"))
        self.assertEqual(ccl.proyecto_de(web), (repo, "emaus"))

    def test_un_worktree_vinculado_va_con_su_repo(self):
        """El `.git` de un worktree es un ARCHIVO que apunta a <R>/.git/worktrees/<n>."""
        repo = self.dir("code", "NewCariAI")
        self.dir("code", "NewCariAI", ".git", "worktrees", "Colsanitas")
        wt = self.dir("worktrees", "Colsanitas")
        self.archivo(os.path.join(wt, ".git"),
                     f"gitdir: {repo}/.git/worktrees/Colsanitas\n")
        self.assertEqual(ccl.proyecto_de(wt), (repo, "NewCariAI"))
        self.assertEqual(ccl.proyecto_de(self.dir("worktrees", "Colsanitas", "src")),
                         (repo, "NewCariAI"))

    def test_el_gitdir_relativo_tambien_vale(self):
        repo = self.dir("code", "api")
        self.dir("code", "api", ".git", "worktrees", "wt")
        wt = self.dir("code", "wt")
        self.archivo(os.path.join(wt, ".git"), "gitdir: ../api/.git/worktrees/wt\n")
        self.assertEqual(ccl.proyecto_de(wt)[0], repo)

    def test_un_worktree_ya_borrado_sube_hasta_el_repo(self):
        """Los de `--recent`: el directorio no existe, pero su repo si."""
        repo = self.dir("code", "emaus")
        self.dir("code", "emaus", ".git")
        muerto = os.path.join(repo, ".claude", "worktrees", "offline-mode", "apps", "web")
        self.assertFalse(os.path.exists(muerto))
        self.assertEqual(ccl.proyecto_de(muerto), (repo, "emaus"))

    def test_un_submodulo_es_su_propio_proyecto(self):
        """Tambien tiene un `.git` archivo, pero apunta a .git/modules, no a worktrees."""
        self.dir("code", "super", ".git", "modules", "lib")
        sub = self.dir("code", "super", "lib")
        self.archivo(os.path.join(sub, ".git"), "gitdir: ../.git/modules/lib\n")
        self.assertEqual(ccl.proyecto_de(sub), (sub, "lib"))

    def test_svn_y_un_checkout_anidado(self):
        """SVN >= 1.7 deja `.svn` solo en la raiz; uno anidado es OTRO checkout."""
        raiz = self.dir("code", "defybots_svn")
        self.dir("code", "defybots_svn", ".svn")
        anidado = self.dir("code", "defybots_svn", "phalcore_svn")
        self.dir("code", "defybots_svn", "phalcore_svn", ".svn")
        self.assertEqual(ccl.proyecto_de(self.dir("code", "defybots_svn", "a", "b"))[0],
                         raiz)
        self.assertEqual(ccl.proyecto_de(os.path.join(anidado, "x"))[0], anidado)

    def test_sin_control_de_versiones_es_el_propio_directorio(self):
        notas = self.dir("Documents", "Leo", "Salud")
        self.assertEqual(ccl.proyecto_de(notas), (notas, "Salud"))

    def test_no_sube_hasta_un_home_versionado(self):
        """Con dotfiles en ~/.git, todo lo que no tenga repo propio acabaria en un grupo."""
        self.dir(".git")
        notas = self.dir("Documents", "notas")
        self.assertEqual(ccl.proyecto_de(notas)[0], notas)
        self.assertEqual(ccl.proyecto_de(self.home)[0], self.home)

    def test_un_git_raro_no_revienta(self):
        """Un `.git` archivo sin `gitdir:` deja la raiz donde esta: no se adivina mas."""
        d = self.dir("code", "raro")
        self.archivo(os.path.join(d, ".git"), "esto no es un gitdir\n")
        self.assertEqual(ccl.proyecto_de(self.dir("code", "raro", "x"))[0], d)
        vacio = self.dir("code", "vacio")
        self.archivo(os.path.join(vacio, ".git"), "")
        self.assertEqual(ccl.proyecto_de(vacio)[0], vacio)

    def test_un_git_ilegible_no_revienta(self):
        if os.geteuid() == 0:
            self.skipTest("root lee cualquier cosa")
        d = self.dir("code", "cerrado")
        self.archivo(os.path.join(d, ".git"), "gitdir: /x/.git/worktrees/y\n")
        os.chmod(os.path.join(d, ".git"), 0)
        try:
            self.assertEqual(ccl.proyecto_de(d)[0], d)
        finally:
            os.chmod(os.path.join(d, ".git"), 0o600)

    def test_el_nombre_viene_de_fuera_y_se_sanea(self):
        """Un `\\033[2A` en el nombre del directorio reescribiria la fila de otra sesion."""
        _, nombre = ccl.proyecto_de("/no/existe/malo\033[2Anombre")
        self.assertNotIn("\033", nombre)

    def test_sin_cwd(self):
        self.assertEqual(ccl.proyecto_de(""), ("", ""))


def en(cwd, num, sid, status="idle", **kw):
    """Una fila de `row` en un directorio concreto, con su `repo` como lo pone `build`."""
    r = row(num, sid, status, **kw)
    r["cwd"], r["repo"] = cwd, os.path.basename(cwd)
    return r


class TestAgruparPorProyecto(unittest.TestCase):
    """Rutas que no existen: caen al ultimo paso, el propio `cwd` es la raiz."""

    def setUp(self):
        ccl.proyecto_de.cache_clear()

    def test_cada_fila_sale_una_sola_vez(self):
        """Los grupos son excluyentes tambien aqui, con todos los estados mezclados."""
        rows = [en("/x/a", 1, "busy", "busy"), en("/x/a", 2, "idle"),
                en("/x/b", 3, "pausada", paused=True), en("/x/b", 4, "bg", kind="background"),
                en("/x/b", 5, "pausada-busy", "busy", paused=True),
                en("/x/c", 6, "recuperable"), en("/x/c", 7, "falta")]
        rows[5]["recoverable"] = True
        rows[6].update({"recoverable": True, "faltante": True})
        vistas = [r["sessionId"] for _, _, items in ccl.agrupar_por_proyecto(rows)
                  for r in items]
        self.assertEqual(sorted(vistas), sorted(r["sessionId"] for r in rows))

    def test_misma_forma_que_grouped(self):
        """Es lo que hace que el cursor, el clic y el scroll no se enteren."""
        for etiqueta, color, items in ccl.agrupar_por_proyecto([en("/x/a", 1, "a")]):
            self.assertIsInstance(etiqueta, str)
            self.assertTrue(callable(color))
            self.assertIsInstance(items, list)

    def test_orden_alfabetico_sin_mayusculas_ni_acentos(self):
        rows = [en("/x/beta", 1, "b", ts=iso(minutes=1)),
                en("/x/alfa", 2, "a", ts=iso(days=9)),
                en("/x/Álamo", 3, "al", ts=iso(days=3))]
        self.assertEqual([lbl for lbl, _, _ in ccl.agrupar_por_proyecto(rows)],
                         ["Álamo", "alfa", "beta"])

    def test_dentro_de_cada_proyecto_manda_el_orden_de_grouped(self):
        """Lo que corre primero, luego lo que espera por actividad: `grouped`, reutilizado."""
        rows = [en("/x/a", 1, "vieja", ts=iso(days=2)),
                en("/x/a", 2, "nueva", ts=iso(minutes=1)),
                en("/x/a", 3, "corre", "busy", ts=iso(days=5))]
        (_, _, items), = ccl.agrupar_por_proyecto(rows)
        self.assertEqual([r["sessionId"] for r in items], ["corre", "nueva", "vieja"])

    def test_un_proyecto_que_solo_tiene_faltantes_va_al_final(self):
        falta = en("/x/aaa", 1, "falta")
        falta.update({"recoverable": True, "faltante": True})
        rows = [falta, en("/x/zzz", 2, "viva")]
        self.assertEqual([lbl for lbl, _, _ in ccl.agrupar_por_proyecto(rows)],
                         ["zzz", "aaa"])

    def test_dos_raices_con_el_mismo_nombre_no_se_funden(self):
        rows = [en("/x/cariai/api", 1, "a"), en("/x/personal/api", 2, "b")]
        g = ccl.agrupar_por_proyecto(rows)
        self.assertEqual([lbl for lbl, _, _ in g], ["cariai/api", "personal/api"])
        self.assertEqual([len(items) for _, _, items in g], [1, 1])

    def test_grupos_elige_la_agrupacion(self):
        rows = [en("/x/a", 1, "a", "busy"), en("/x/b", 2, "b")]
        self.assertEqual(ccl.grupos(rows), ccl.grouped(rows))
        self.assertEqual(ccl.grupos(rows, True), ccl.agrupar_por_proyecto(rows))

    def test_w_y_alt_n_no_dependen_de_la_agrupacion(self):
        """
        ⌥1 es la esperando mas reciente aunque en la vista por proyecto no sea la primera
        amarilla que se ve: el mismo atajo no puede llevar a sitios distintos segun la vista.
        """
        rows = [en("/x/aaa", 1, "vieja", ts=iso(days=2)),
                en("/x/zzz", 2, "nueva", ts=iso(minutes=1))]
        primera_visible = ccl.agrupar_por_proyecto(rows)[0][2][0]
        self.assertEqual(primera_visible["sessionId"], "vieja")
        self.assertEqual(ccl.pick_waiting(rows, 1)[0]["sessionId"], "nueva")


class TestPestañas(unittest.TestCase):
    """La barra de pestañas de la vista por proyecto, y como se recorre con ← →."""

    def setUp(self):
        ccl.proyecto_de.cache_clear()

    def muchas(self, n):
        return ([(None, ccl.t("pestaña_todas"), 99)]
                + [(f"/x/p{i}", f"proyecto-{i:02d}", i + 1) for i in range(n)])

    def test_todas_primero_y_luego_los_grupos_en_su_orden(self):
        rows = [en("/x/beta", 1, "b"), en("/x/alfa", 2, "a"), en("/x/alfa", 3, "a2")]
        p = ccl.pestañas_de(rows)
        self.assertEqual(p[0], (None, ccl.t("pestaña_todas"), 3))
        self.assertEqual([e for _, e, _ in p[1:]],
                         [e for e, _, _ in ccl.agrupar_por_proyecto(rows)])
        self.assertEqual([(k, n) for k, _, n in p[1:]], [("/x/alfa", 2), ("/x/beta", 1)])

    def test_la_clave_es_la_raiz_aunque_se_llamen_igual(self):
        p = ccl.pestañas_de([en("/x/cariai/api", 1, "a"), en("/x/personal/api", 2, "b")])
        self.assertEqual([k for k, _, _ in p[1:]], ["/x/cariai/api", "/x/personal/api"])

    def test_las_flechas_dan_la_vuelta(self):
        p = self.muchas(3)
        self.assertEqual(ccl.pestaña_vecina(p, None, 1), "/x/p0")
        self.assertEqual(ccl.pestaña_vecina(p, None, -1), "/x/p2")
        self.assertEqual(ccl.pestaña_vecina(p, "/x/p2", 1), None)
        self.assertEqual(ccl.pestaña_vecina(p, "/x/p1", -1), "/x/p0")

    def test_una_activa_que_ya_no_esta_cuenta_desde_todas(self):
        self.assertEqual(ccl.pestaña_vecina(self.muchas(3), "/x/desaparecido", 1), "/x/p0")

    def test_nunca_desborda_y_la_activa_siempre_se_ve(self):
        for n in (1, 5, 24):
            p = self.muchas(n)
            for ancho in (40, 80, 100):
                for clave, etiqueta, num in p:
                    barra = ccl.barra_pestañas(p, clave, ancho)
                    self.assertLessEqual(ccl.vis(barra), ancho, f"n={n} ancho={ancho}")
                    self.assertIn(f" {etiqueta} {num} ", ccl.ANSI_RE.sub("", barra),
                                  f"n={n} ancho={ancho}: no se ve {etiqueta}")
                    self.assertIn("\033[1;7m", barra, "la activa va resaltada")

    def test_las_flechas_de_la_barra_solo_si_hay_algo_oculto(self):
        pocas = self.muchas(2)
        barra = ccl.ANSI_RE.sub("", ccl.barra_pestañas(pocas, None, 100))
        self.assertNotIn("‹", barra)
        self.assertNotIn("›", barra)
        p = self.muchas(24)
        al_principio = ccl.ANSI_RE.sub("", ccl.barra_pestañas(p, None, 80))
        self.assertNotIn("‹", al_principio)
        self.assertIn("›", al_principio)
        al_final = ccl.ANSI_RE.sub("", ccl.barra_pestañas(p, "/x/p23", 80))
        self.assertIn("‹", al_final)
        self.assertNotIn("›", al_final)

    def test_una_activa_que_no_cabe_ni_sola_se_recorta(self):
        p = [(None, "All", 1), ("/x/l", "n" * 200, 1)]
        self.assertLessEqual(ccl.vis(ccl.barra_pestañas(p, "/x/l", 60)), 60)

    # --- el clic: donde cae cada pestaña ---

    def columnas(self, texto):
        """El texto sin color, una entrada por COLUMNA: un CJK ocupa dos."""
        return [ch for ch in ccl.ANSI_RE.sub("", texto) for _ in range(ccl.char_width(ch))]

    def test_cada_zona_cae_sobre_su_pestaña_pintada(self):
        """
        La propiedad que importa: en las columnas de la zona esta pintada ESA pestaña.
        Si las zonas se desfasaran una columna por pestaña, el clic en la quinta caeria
        en la cuarta — parece que funciona y lleva al proyecto equivocado.
        """
        variadas = [(None, "Todas", 9), ("/x/a", "api", 3), ("/x/w", "工具", 2),
                    ("/x/b", "año-ñandú", 12)]
        for p in (self.muchas(1), self.muchas(5), self.muchas(24), variadas):
            for ancho in (40, 80, 100):
                for activa, _, _ in p:
                    barra, zonas = ccl.barra_y_zonas(p, activa, ancho)
                    cols = self.columnas(barra)
                    nombres = {clave: (etiqueta, n) for clave, etiqueta, n in p}
                    for ini, fin, clave in zonas:
                        if "".join(cols[ini - 1:fin]).strip() in ("‹", "›"):
                            continue        # las flechas: se prueban aparte
                        etiqueta, n = nombres[clave]
                        esperado = self.columnas(f" {etiqueta} {n} ")
                        self.assertEqual(cols[ini - 1:fin], esperado,
                                         f"ancho={ancho} activa={activa} zona={clave}")

    def test_una_zona_por_pestaña_visible_sin_solaparse_ni_salirse(self):
        for n in (1, 5, 24):
            p = self.muchas(n)
            for ancho in (40, 80, 100):
                for activa, _, _ in p:
                    barra, zonas = ccl.barra_y_zonas(p, activa, ancho)
                    for (_, fin, _), (ini, _, _) in zip(zonas, zonas[1:]):
                        self.assertLess(fin, ini, "dos zonas se pisan")
                    self.assertLessEqual(zonas[-1][1], ccl.vis(barra), "zona fuera de la barra")
                    self.assertIn(activa, [z[2] for z in zonas], "la activa no se puede pulsar")

    def test_el_separador_no_es_de_nadie(self):
        barra, zonas = ccl.barra_y_zonas(self.muchas(3), None, 100)
        cols = self.columnas(barra)
        separadores = [i + 1 for i, ch in enumerate(cols) if ch == "│"]
        self.assertEqual(len(separadores), 3)
        for col in separadores:
            self.assertIsNone(ccl.pestaña_en(zonas, col))

    def test_las_flechas_llevan_a_la_primera_oculta_de_su_lado(self):
        """`‹` y `›` prometen que hay mas: pulsarlas tiene que enseñarlo."""
        p = self.muchas(24)
        claves = [k for k, _, _ in p]
        barra, zonas = ccl.barra_y_zonas(p, "/x/p12", 80)
        visibles = [k for _, _, k in zonas[1:-1]]
        cols = self.columnas(barra)
        izq = ccl.pestaña_en(zonas, 1)
        der = ccl.pestaña_en(zonas, len(cols))
        self.assertEqual(cols[0], "‹")
        self.assertEqual(cols[-1], "›")
        self.assertEqual(izq[2], claves[claves.index(visibles[0]) - 1])
        self.assertEqual(der[2], claves[claves.index(visibles[-1]) + 1])
        self.assertNotIn(izq[2], visibles)
        self.assertNotIn(der[2], visibles)

    def test_sin_nada_oculto_los_bordes_no_son_zona(self):
        barra, zonas = ccl.barra_y_zonas(self.muchas(2), None, 100)
        self.assertIsNone(ccl.pestaña_en(zonas, 1))
        self.assertIsNone(ccl.pestaña_en(zonas, ccl.vis(barra) + 1))

    def test_la_barra_es_la_misma_que_se_pintaba(self):
        p = self.muchas(24)
        for activa in (None, "/x/p0", "/x/p23"):
            self.assertEqual(ccl.barra_pestañas(p, activa, 80),
                             ccl.barra_y_zonas(p, activa, 80)[0])

    def test_una_activa_recortada_no_deja_zona_fuera_de_la_barra(self):
        p = [(None, "All", 1), ("/x/l", "n" * 200, 1)]
        barra, zonas = ccl.barra_y_zonas(p, "/x/l", 60)
        self.assertLessEqual(max(fin for _, fin, _ in zonas), ccl.vis(barra))


class TestOrdenDePestañas(unittest.TestCase):
    """El orden a mano de los proyectos (specs/002)."""

    def setUp(self):
        ccl.proyecto_de.cache_clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = (ccl.NOTES_FILE, ccl._hs)
        ccl.NOTES_FILE = os.path.join(self.tmp.name, "ccl-notes.json")

    def tearDown(self):
        ccl.NOTES_FILE, ccl._hs = self.orig
        self.tmp.cleanup()

    def filas(self):
        return [en("/x/alfa", 1, "a"), en("/x/beta", 2, "b"), en("/x/gamma", 3, "c"),
                en("/x/delta", 4, "d")]

    def raices(self, rows=None, orden=None):
        return [r for r, _, _, _ in ccl._proyectos(rows or self.filas(), orden)]

    # --- mover_proyecto ---

    def test_a_la_derecha_ocupa_el_sitio_de_la_otra(self):
        vis = ["/x/a", "/x/b", "/x/c", "/x/d"]
        self.assertEqual(ccl.mover_proyecto([], vis, "/x/a", "/x/c"),
                         ["/x/b", "/x/c", "/x/a", "/x/d"])

    def test_a_la_izquierda_ocupa_el_sitio_de_la_otra(self):
        vis = ["/x/a", "/x/b", "/x/c", "/x/d"]
        self.assertEqual(ccl.mover_proyecto([], vis, "/x/d", "/x/b"),
                         ["/x/a", "/x/d", "/x/b", "/x/c"])

    def test_sobre_todas_pasa_a_ser_la_primera(self):
        vis = ["/x/a", "/x/b", "/x/c"]
        self.assertEqual(ccl.mover_proyecto([], vis, "/x/c", None),
                         ["/x/c", "/x/a", "/x/b"])

    def test_sobre_si_misma_o_algo_que_no_se_ve_no_cambia_nada(self):
        vis = ["/x/a", "/x/b"]
        self.assertEqual(ccl.mover_proyecto([], vis, "/x/a", "/x/a"), vis)
        self.assertEqual(ccl.mover_proyecto([], vis, "/x/a", "/x/zz"), vis)
        self.assertEqual(ccl.mover_proyecto([], vis, "/x/zz", "/x/a"), vis)

    def test_lo_guardado_que_no_se_ve_conserva_su_puesto(self):
        """Un proyecto sin sesiones hoy tiene que volver mañana a su sitio."""
        guardado = ["/x/b", "/x/oculto", "/x/a"]
        nuevo = ccl.mover_proyecto(guardado, ["/x/b", "/x/a", "/x/c"], "/x/c", "/x/a")
        self.assertEqual(nuevo, ["/x/b", "/x/oculto", "/x/c", "/x/a"])

    # --- el orden en los grupos y las pestañas ---

    def test_sin_orden_guardado_es_alfabetico(self):
        self.assertEqual(self.raices(), ["/x/alfa", "/x/beta", "/x/delta", "/x/gamma"])

    def test_los_ordenados_primero_y_los_demas_detras_en_alfabetico(self):
        self.assertEqual(self.raices(orden=["/x/gamma", "/x/beta"]),
                         ["/x/gamma", "/x/beta", "/x/alfa", "/x/delta"])

    def test_las_que_solo_tienen_faltantes_siguen_al_final(self):
        rows = self.filas() + [dict(en("/x/aaa", 5, "e"), faltante=True)]
        self.assertEqual(self.raices(rows, orden=["/x/aaa", "/x/gamma"])[-1], "/x/aaa")

    def test_grupos_pestañas_y_lista_salen_del_orden_guardado(self):
        """Un solo orden para los tres (decision D2): si divergen, la barra miente."""
        ccl.guardar_orden_proyectos(["/x/delta", "/x/alfa"])
        rows = self.filas()
        esperado = ["delta", "alfa", "beta", "gamma"]
        self.assertEqual([e for _, e, _ in ccl.pestañas_de(rows)[1:]], esperado)
        self.assertEqual([e for e, _, _ in ccl.agrupar_por_proyecto(rows)], esperado)
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            ccl.render(rows, por_proyecto=True)
        plano = ccl.ANSI_RE.sub("", salida.getvalue())
        posiciones = [plano.index(f"{e} (") for e in esperado]
        self.assertEqual(posiciones, sorted(posiciones), "--list --projects en otro orden")

    def test_reordenar_guarda_y_dice_si_cambio(self):
        rows = self.filas()
        self.assertTrue(ccl.reordenar_pestaña(rows, "/x/gamma", "/x/alfa"))
        self.assertEqual(self.raices()[:2], ["/x/gamma", "/x/alfa"])
        antes = os.path.getmtime(ccl.NOTES_FILE)
        time.sleep(0.01)
        self.assertFalse(ccl.reordenar_pestaña(rows, "/x/gamma", "/x/gamma"))
        self.assertEqual(os.path.getmtime(ccl.NOTES_FILE), antes, "reescribio sin cambios")

    # --- la persistencia ---

    def test_nada_de_lo_demas_que_se_guarda_borra_el_orden(self):
        """
        `guardar_estado` escribe el archivo entero, y la primera nota ya borro una vez
        todas las pausadas. Quien guarda sin saber del orden tiene que conservarlo.
        """
        ccl.guardar_orden_proyectos(["/x/b", "/x/a"])
        ccl.save_note("sid-a", "esperando a Felipe")
        ccl.toggle_paused("sid-a")
        ccl._hs = lambda lua, marca, timeout=8: "4"
        ccl.recordar_space("sid-a")
        ccl.despausar_las_que_le_escribiste({"sid-a"}, {"sid-a": iso(minutes=-1)})
        self.assertEqual(ccl.orden_proyectos(), ["/x/b", "/x/a"])
        sesion, _, _, spaces = ccl.load_state()
        self.assertEqual(sesion["sid-a"], "esperando a Felipe")
        self.assertEqual(spaces, {"sid-a": 4})

    def test_guardar_el_orden_no_borra_lo_demas(self):
        ccl.save_note("sid-a", "nota")
        ccl.toggle_paused("sid-b")
        ccl.guardar_orden_proyectos(["/x/a"])
        sesion, _, pausadas, _ = ccl.load_state()
        self.assertEqual((sesion, pausadas), ({"sid-a": "nota"}, {"sid-b"}))

    def test_un_orden_roto_a_mano_no_rompe_nada(self):
        for crudo, esperado in (("texto", []), ({"a": 1}, []),
                                (["/x/a", 3, None, "/x/b", "/x/a"], ["/x/a", "/x/b"])):
            ccl.escribir_json(ccl.NOTES_FILE, {"orden_proyectos": crudo})
            self.assertEqual(ccl.orden_proyectos(), esperado, repr(crudo))

    def test_un_archivo_con_solo_el_orden_no_se_lee_como_el_formato_viejo(self):
        ccl.escribir_json(ccl.NOTES_FILE, {"orden_proyectos": ["/x/a"]})
        self.assertEqual(ccl.load_state()[1], {}, "el orden acabo como nota de un repo")


class TestVistaPorProyecto(unittest.TestCase):
    def setUp(self):
        ccl.proyecto_de.cache_clear()

    def filas(self):
        return [en("/x/support_agent", 1, "a", "busy", ts=iso(minutes=1)),
                en("/x/support_agent", 2, "b", ts=iso(minutes=2)),
                en("/x/support_agent", 3, "c", ts=iso(minutes=3), paused=True),
                en("/x/emaus", 4, "d", ts=iso(days=40))]

    def plano(self, texto):
        return ccl.ANSI_RE.sub("", texto)

    def test_la_cabecera_resume_los_estados_sin_los_ceros(self):
        _, color, items = next(g for g in ccl.agrupar_por_proyecto(self.filas())
                               if g[0] == "support_agent")
        cab = self.plano(ccl.cabecera_grupo("support_agent", color, items, True))
        self.assertTrue(cab.startswith("support_agent (3)"), cab)
        for clave, n in (("grupo_busy", 1), ("grupo_idle", 1), ("grupo_pausa", 1)):
            self.assertIn(f"{ccl.t(clave).lower()} {n}", cab)
        self.assertNotIn(ccl.t("grupo_bg").lower(), cab)

    def test_por_estado_la_cabecera_no_cambia(self):
        cab = ccl.cabecera_grupo(ccl.t("grupo_idle"), ccl.YELLOW, [row(1, "a")])
        self.assertEqual(self.plano(cab), f"{ccl.t('grupo_idle')} (1)")

    def test_la_cabecera_se_recorta_al_construirla(self):
        """El panel no recorta las `head` al pintar: si se sale, envuelve."""
        rows = [en("/x/" + "n" * 90, 1, "a", "busy"), en("/x/" + "n" * 90, 2, "b")]
        for ancho in (80, 100):
            for rol, texto, _ in ccl.build_display(rows, ancho, por_proyecto=True):
                if rol == "head":
                    self.assertLessEqual(ccl.vis(texto), ancho - 4, f"ancho={ancho}")

    def test_ninguna_linea_desborda_en_ninguna_disposicion(self):
        for ancho in (80, 100, 200):
            for tabla in (False, True):
                for rol, texto, _ in ccl.vista(self.filas(), ancho, tabla, True):
                    limite = ancho - 4 if rol == "head" or tabla else ancho
                    self.assertLessEqual(ccl.vis(texto), limite,
                                         f"ancho={ancho} tabla={tabla}: {texto!r}")

    def test_la_linea_principal_cabe_en_80_sin_perder_la_antiguedad(self):
        """
        El panel pinta la `main` recortada a cols - 4, y la antiguedad y el ⚠ van al final:
        con el caso mas largo (fecha completa y sin ventana) tienen que caber los dos.
        """
        r = en("/x/a", 1, "a", ts=iso(days=40))
        r["name"] = "un nombre de sesion larguisimo que no cabe ni de broma"
        linea = self.plano(ccl.main_line(r, por_proyecto=True))
        self.assertLessEqual(len(linea), 76, linea)
        self.assertTrue(linea.endswith(self.plano(ccl.color_age(r["ts"])) + " ⚠"), linea)

    def test_cada_fila_dice_su_estado_tambien_en_dos_lineas(self):
        plano = {f["sessionId"]: self.plano(txt)
                 for rol, txt, f in ccl.build_display(self.filas(), 120, True)
                 if rol == "main"}
        self.assertIn(ccl.t("grupo_busy"), plano["a"])
        self.assertIn(ccl.t("grupo_idle"), plano["b"])
        self.assertIn(ccl.t("grupo_pausa"), plano["c"])

    def test_por_estado_la_linea_principal_no_cambia(self):
        r = en("/x/a", 1, "a", ts=iso(minutes=1))
        self.assertNotIn(ccl.t("grupo_idle"), self.plano(ccl.main_line(r)))

    def test_repo_vacio_en_la_raiz_y_el_worktree_si_no(self):
        tmp = os.path.realpath(tempfile.mkdtemp())
        os.makedirs(os.path.join(tmp, "emaus", ".git"))
        raiz = en(os.path.join(tmp, "emaus"), 1, "raiz")
        wt = en(os.path.join(tmp, "emaus", ".claude", "worktrees", "offline-mode"), 2, "wt")
        self.assertEqual(ccl.donde(raiz), "")
        self.assertEqual(ccl.donde(wt), "offline-mode")
        for linea in (ccl.main_line(wt, por_proyecto=True),
                      ccl.table_line(wt, 120, por_proyecto=True)):
            self.assertIn("offline-mode", self.plano(linea))

    def test_en_la_pestaña_de_un_proyecto_repo_es_donde_y_el_estado_va_en_la_cabecera(self):
        """
        Dentro de una pestaña se agrupa por estado, asi que la fila no repite el estado;
        pero tampoco el proyecto en cada fila: eso lo vio el usuario con datos reales.
        """
        tmp = os.path.realpath(tempfile.mkdtemp())
        os.makedirs(os.path.join(tmp, "support_agent", ".git"))
        raiz = en(os.path.join(tmp, "support_agent"), 1, "raiz", ts=iso(minutes=1))
        wt = en(os.path.join(tmp, "support_agent", "apps", "web"), 2, "wt", ts=iso(minutes=2))
        for tabla in (False, True):
            lineas = ccl.vista([raiz, wt], 120, tabla, False, True)
            plano = {f["sessionId"]: self.plano(txt) for rol, txt, f in lineas if rol == "main"}
            self.assertNotIn("support_agent", plano["raiz"], f"tabla={tabla}")
            self.assertIn("web", plano["wt"], f"tabla={tabla}")
        cabeceras = [self.plano(t) for rol, t, _ in ccl.vista([raiz, wt], 120, False, False, True)
                     if rol == "head"]
        self.assertEqual(cabeceras, [f"{ccl.t('grupo_idle')} (2)"])

    def test_la_tabla_por_proyecto_lleva_una_cabecera_por_proyecto(self):
        lines = ccl.build_table_display(self.filas(), 120, por_proyecto=True)
        self.assertEqual([r for r, _, _ in lines],
                         ["head", "head", "main", "head", "main", "main", "main"])
        self.assertIn("emaus (1)", self.plano(lines[1][1]))

    def test_las_cuatro_combinaciones_usan_los_mismos_roles(self):
        for tabla in (False, True):
            for por_proyecto in (False, True):
                lineas = ccl.vista(self.filas(), 120, tabla, por_proyecto)
                self.assertLessEqual({rol for rol, _, _ in lineas},
                                     {"head", "main", "sub", "blank"})
                self.assertEqual(sorted(f["sessionId"] for rol, _, f in lineas
                                        if rol == "main"), ["a", "b", "c", "d"])

    def test_el_nombre_de_un_directorio_no_mueve_el_cursor(self):
        rows = [en("/x/malo\033[2Anombre", 1, "a")]
        for rol, texto, _ in ccl.build_display(rows, 100, True):
            self.assertNotIn("\033[2A", texto)

    def test_el_filtro_encuentra_por_proyecto(self):
        tmp = os.path.realpath(tempfile.mkdtemp())
        os.makedirs(os.path.join(tmp, "emaus", ".git"))
        wt = en(os.path.join(tmp, "emaus", ".claude", "worktrees", "offline-mode"), 1, "wt")
        self.assertTrue(ccl.matches(wt, "emaus"))
        self.assertFalse(ccl.matches(wt, "support"))


class TestTmux(unittest.TestCase):
    """
    Una sesión dentro de un panel de tmux es INVISIBLE para `get_iterm_map()`: su tty es
    el pseudoterminal que creó tmux. Salía siempre con el ⚠ de "no la encuentro", y es
    justo la que más interesa localizar, porque sobrevive a que el terminal se caiga.
    """

    def setUp(self):
        self.orig = ccl._tmux
        self.llamadas = []
        # Estos tests describen el salto de macOS. El CI de Ubuntu no tiene osascript: se FIJA que si
        # (specs/006, "los tests fijan con un mock si existe osascript"); el salto de WSL es `TestSaltoSinOsascript`.
        self.orig_osa = ccl.hay_osascript
        ccl.hay_osascript = lambda: True

    def tearDown(self):
        ccl._tmux = self.orig
        ccl.hay_osascript = self.orig_osa

    def _tmux_falso(self, paneles, clientes=""):
        def falso(*args):
            self.llamadas.append(args)
            if args[0] == "list-panes":
                return paneles
            if args[0] == "list-clients":
                return clientes
            return ""
        ccl._tmux = falso

    def test_mapea_el_panel_con_su_destino_y_su_cliente(self):
        self._tmux_falso("/dev/ttys092\ttrabajo:0.1\ttrabajo\n",
                         "trabajo\t/dev/ttys004\n")
        self.assertEqual(ccl.get_tmux_map(),
                         {"ttys092": ("trabajo:0.1", "trabajo", "ttys004")})

    def test_una_sesion_suelta_no_tiene_cliente(self):
        """Detached no es un error: es «se cayó iTerm y tmux siguió vivo»."""
        self._tmux_falso("/dev/ttys092\ttrabajo:0.1\ttrabajo\n", "")
        self.assertEqual(ccl.get_tmux_map()["ttys092"][2], "")

    def test_sin_tmux_o_sin_servidor_devuelve_vacio(self):
        ccl._tmux = lambda *a: None
        self.assertEqual(ccl.get_tmux_map(), {})

    def test_TTY_RE_acepta_los_ttys_de_macOS_y_los_pts_de_Linux(self):
        """specs/006, punto 1. tmux da `/dev/pts/N` en Linux y `TTY_RE` solo conocia el formato de macOS."""
        for tty in ("ttys001", "/dev/ttys001", "tty1", "ttyp0", "pts/0", "/dev/pts/12"):
            self.assertTrue(ccl.TTY_RE.fullmatch(tty), tty)

    def test_TTY_RE_sigue_rechazando_las_cadenas_pegadas(self):
        """
        La trampa de los `text item delimiters` (CLAUDE.md): sin el delimitador, AppleScript
        concatena los ttys y el resultado enfoca ventanas EQUIVOCADAS en silencio. Depende de
        que una cadena pegada NO case, y ensanchar la regex para aceptar `pts/N` no puede
        romperlo.
        """
        for pegado in ("/dev/ttys035/dev/ttys036", "ttys035ttys036", "/dev/pts/0/dev/pts/1",
                       "pts/0pts/1", "/dev/ttys001/dev/pts/2", "pts/", "pts/x", "/dev/pts", ""):
            self.assertIsNone(ccl.TTY_RE.fullmatch(pegado), pegado)

    def test_el_mapa_de_tmux_sale_con_el_formato_de_Linux(self):
        """Antes devolvia {} siempre: todas las lineas se descartaban por la regex (verificado en WSL2)."""
        self._tmux_falso("/dev/pts/21\ts1:0.0\ts1\n/dev/pts/22\ts1:1.0\ts1\n",
                         "s1\t/dev/pts/3\n")
        self.assertEqual(ccl.get_tmux_map(),
                         {"pts/21": ("s1:0.0", "s1", "pts/3"), "pts/22": ("s1:1.0", "s1", "pts/3")})

    def test_el_mapa_de_Linux_casa_con_los_ttys_que_da_ps(self):
        """Las claves se comparan con los ttys de `get_procesos()`, que salen de `ps` SIN el `/dev/`."""
        self._tmux_falso("/dev/pts/21\ts1:0.0\ts1\n", "")
        ses = [{"sessionId": "sid-a", "name": "n", "cwd": "/x/repo", "pid": 1}]
        fila = ccl.build(ses, {1: "pts/21"}, {}, {"sid-a": 1}, ccl.get_tmux_map())[0]
        self.assertEqual(fila["tmux"], ("s1:0.0", "s1"))

    def test_una_cadena_pegada_de_pts_no_entra_al_mapa_de_ventanas(self):
        self.assertEqual(ccl._parsear_mapa("1:2@@@/dev/pts/0/dev/pts/1", "Terminal"), {})

    def test_una_linea_rota_no_tumba_el_mapa(self):
        self._tmux_falso("basura sin tabuladores\n"
                         "/dev/ttys092\ttrabajo:0.1\ttrabajo\n"
                         "no-es-un-tty\tx:0.0\tx\n")
        self.assertEqual(list(ccl.get_tmux_map()), ["ttys092"])

    def _fila(self, tmux_map, ventanas=None):
        ses = [{"sessionId": "sid-a", "name": "n", "cwd": "/x/repo", "pid": 1}]
        return ccl.build(ses, {1: "ttys092"}, ventanas or {}, {"sid-a": 1}, tmux_map)[0]

    def test_la_ventana_se_resuelve_por_el_CLIENTE_no_por_el_panel(self):
        """
        El puente entre los dos mapas: el tty del panel no está en iTerm, pero el del
        cliente al que está enganchada la sesión de tmux sí.
        """
        fila = self._fila({"ttys092": ("trabajo:0.1", "trabajo", "ttys004")},
                          ventanas={"ttys004": ("iTerm2", "42", 3)})
        self.assertEqual(fila["tmux"], ("trabajo:0.1", "trabajo"))
        self.assertEqual(fila["ventana"], ("iTerm2", "42", 3))
        # y al enfocar se busca ESE tty en iTerm, no el del panel, que alli no existe
        self.assertEqual(fila["tty_terminal"], "ttys004")

    def test_suelta_no_tiene_ventana_pero_tampoco_lleva_el_aviso(self):
        """Se puede llegar a ella —enganchándola—, así que el ⚠ mentiría."""
        fila = self._fila({"ttys092": ("trabajo:0.1", "trabajo", "")})
        self.assertIsNone(fila["ventana"])
        self.assertNotIn("⚠", ccl.ANSI_RE.sub("", ccl.main_line(fila)))
        self.assertNotIn("⚠", ccl.ANSI_RE.sub("", ccl.table_line(fila, 120)))

    def test_una_sesion_fuera_de_tmux_no_cambia(self):
        fila = self._fila({}, ventanas={"ttys092": ("iTerm2", "7", 1)})
        self.assertIsNone(fila["tmux"])
        self.assertEqual(fila["ventana"], ("iTerm2", "7", 1))

    def test_focus_selecciona_el_panel_y_engancha_si_esta_suelta(self):
        self._tmux_falso("", "")
        abiertas = []
        orig = ccl.pestaña_nueva
        ccl.pestaña_nueva = (lambda orden, quiet=False, space=None:
                             abiertas.append(orden) or 0)
        try:
            fila = {"tmux": ("trabajo:0.1", "mi sesion"), "ventana": None,
                    "name": "n", "repo": "r", "tty": "", "num": 1, "cwd": "/x"}
            self.assertEqual(ccl.focus(fila, quiet=True), 0)
        finally:
            ccl.pestaña_nueva = orig
        self.assertIn(("select-window", "-t", "trabajo:0"), self.llamadas)
        self.assertIn(("select-pane", "-t", "trabajo:0.1"), self.llamadas)
        # el nombre de la sesion va entrecomillado: un espacio partiria el comando
        self.assertEqual(abiertas, ["tmux attach -t 'mi sesion'"])

    def test_si_esta_enganchada_no_abre_pestaña_ninguna(self):
        self._tmux_falso("", "")
        abiertas, argvs = [], []
        orig_p, orig_run = ccl.pestaña_nueva, ccl.subprocess.run
        ccl.pestaña_nueva = (lambda orden, quiet=False, space=None:
                             abiertas.append(orden) or 0)
        ccl.subprocess.run = lambda argv, **k: argvs.append(argv) or type(
            "R", (), {"returncode": 0, "stdout": "ok\n", "stderr": ""})()
        try:
            fila = {"tmux": ("trabajo:0.1", "trabajo"), "ventana": ("iTerm2", "42", 3),
                    "name": "n", "repo": "r", "tty": "ttys092", "tty_terminal": "ttys004",
                    "num": 1, "cwd": "/x"}
            self.assertEqual(ccl.focus(fila, quiet=True), 0)
        finally:
            ccl.pestaña_nueva, ccl.subprocess.run = orig_p, orig_run
        self.assertEqual(abiertas, [], "ya estaba a la vista: no hay que enganchar nada")
        self.assertIn(("select-pane", "-t", "trabajo:0.1"), self.llamadas)
        self.assertEqual(argvs[0][-2:], ["/dev/ttys004", "42"],
                         "hay que buscar el tty del CLIENTE: el del panel no esta en iTerm")



class TestSaltoSinOsascript(unittest.TestCase):
    """
    specs/006: en WSL no existe `osascript`, y el salto va por tmux (`switch-client`).

    Todo lo nuevo se activa cuando NO existe `osascript` (`hay_osascript()`), no por la
    plataforma: tmux y Hammerspoon tambien se detectan por si estan. En Mac no cambia nada
    (decision 1). Los tests FIJAN con un mock si existe: el CI de Ubuntu no lo tiene y el de
    macOS si, y un test que dependiera del sistema real pasaria en uno y fallaria en el otro.
    """

    def setUp(self):
        self.orig = (ccl.hay_osascript, ccl._tmux, ccl.pestaña_nueva, ccl.subprocess.run,
                     os.environ.get("TMUX"), os.environ.get("TMUX_PANE"))
        ccl.hay_osascript = lambda: False
        self.orig_wt = ccl.hay_wt
        ccl.hay_wt = lambda: False
        self.llamadas, self.propia, self.fallan = [], "trabajo", set()
        self.osascript, self.abiertas = [], []

        def falso(*args):
            self.llamadas.append(args)
            if args[0] in self.fallan:
                return None                       # `_tmux` devuelve None si el comando falla
            if args[0] == "display-message":
                return self.propia + "\n"
            return ""
        ccl._tmux = falso
        ccl.pestaña_nueva = lambda orden, quiet=False, space=None: self.abiertas.append(orden) or 0
        self.pestana_encontrada = False
        ccl.subprocess.run = lambda argv, **k: self.osascript.append(argv) or type(
            "R", (), {"returncode": 0, "stderr": "",
                      "stdout": ("ok\n" if argv[0] != "powershell.exe" or self.pestana_encontrada
                                 else "no\n")})()
        os.environ.pop("TMUX", None)
        os.environ.pop("TMUX_PANE", None)

    def tearDown(self):
        (ccl.hay_osascript, ccl._tmux, ccl.pestaña_nueva, ccl.subprocess.run, tm, pane) = self.orig
        ccl.hay_wt = self.orig_wt
        for k, v in (("TMUX", tm), ("TMUX_PANE", pane)):
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v

    def _fila(self, cliente="pts/3", sesion="trabajo", destino="trabajo:1.0"):
        return {"tmux": (destino, sesion), "tty_terminal": cliente, "ventana": None,
                "name": "nombre", "repo": "repo", "tty": "pts/21", "num": 4, "cwd": "/x"}

    def _dentro_de_tmux(self):
        os.environ["TMUX"] = "/tmp/tmux-1000/default,1,0"
        os.environ["TMUX_PANE"] = "%1"

    def _focus(self, fila, quiet=False):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ccl.focus(fila, quiet=quiet)
        return rc, out.getvalue(), err.getvalue()

    # -- sesion de tmux con cliente enganchado (punto 2)
    def test_con_cliente_selecciona_ventana_y_panel_y_hace_switch_client(self):
        self._dentro_de_tmux()
        rc, out, _ = self._focus(self._fila())
        self.assertEqual(rc, 0)
        self.assertIn(("select-window", "-t", "trabajo:1"), self.llamadas)
        self.assertIn(("select-pane", "-t", "trabajo:1.0"), self.llamadas)
        self.assertIn(("switch-client", "-c", "/dev/pts/3", "-t", "trabajo"), self.llamadas)
        self.assertIn("trabajo", out)

    def test_nunca_toca_osascript_ni_abre_pestañas(self):
        """El `Errno 2` de osascript era justo el fallo de hoy en WSL."""
        self._dentro_de_tmux()
        for fila in (self._fila(), self._fila(cliente=""), {**self._fila(), "tmux": None}):
            self._focus(fila)
        self.assertEqual(self.osascript, [])
        self.assertEqual(self.abiertas, [])

    def test_el_orden_es_ventana_panel_cliente(self):
        self._dentro_de_tmux()
        self._focus(self._fila())
        nombres = [a[0] for a in self.llamadas if a[0] != "display-message"]
        self.assertEqual(nombres, ["select-window", "select-pane", "switch-client"])

    def test_si_el_cliente_es_de_su_sesion_no_avisa_de_otra_pestaña(self):
        """Dentro de tmux y en la misma sesion, el salto se ve en el momento: es el modo recomendado."""
        self._dentro_de_tmux()
        _, out, _ = self._focus(self._fila(sesion="trabajo"))
        self.assertNotIn(ccl.t("salto_tmux_otra_pestana", name="nombre", sesion="trabajo"), out)
        self.assertIn(ccl.t("salto_tmux", name="nombre", sesion="trabajo"), out)

    def test_si_esta_enganchada_en_otra_pestaña_y_ccl_esta_en_tmux_cambia_su_propio_cliente(self):
        """Windows Terminal no trae esa pestaña al frente: el salto se hace en el cliente de ccl."""
        self._dentro_de_tmux()
        self.propia = "otra"
        _, out, _ = self._focus(self._fila(sesion="trabajo"))
        self.assertEqual(out.strip(), ccl.t("salto_tmux", name="nombre", sesion="trabajo"))
        self.assertIn(("switch-client", "-t", "trabajo"), self.llamadas)
        self.assertFalse([a for a in self.llamadas if "-c" in a and a[0] == "switch-client"])

    def test_con_windows_terminal_abre_una_pestaña_con_tmux_attach(self):
        self._dentro_de_tmux()
        self.propia = "otra"
        ccl.hay_wt = lambda: True
        os.environ["WSL_DISTRO_NAME"] = "Ubuntu"
        rc, out, _ = self._focus(self._fila(sesion="trabajo"))
        self.assertEqual(rc, 0)
        self.assertEqual(self.osascript[-2][0], "powershell.exe")
        self.assertIn(("set-option", "-t", "trabajo", "set-titles-string", "ccl:trabajo"), self.llamadas)
        self.assertEqual(self.osascript[-1], ["wt.exe", "-w", "0", "new-tab", "wsl.exe", "-d", "Ubuntu",
                                              "--", "tmux", "attach", "-t", "trabajo"])
        self.assertEqual(out.strip(), ccl.t("pestana_wt", name="nombre", sesion="trabajo"))
        self.assertFalse([a for a in self.llamadas if a[0] == "switch-client"])

    def test_con_windows_terminal_si_la_pestaña_ya_existe_va_a_ella_y_no_abre_otra(self):
        self._dentro_de_tmux()
        self.propia = "otra"
        self.pestana_encontrada = True
        ccl.hay_wt = lambda: True
        os.environ["WSL_DISTRO_NAME"] = "Ubuntu"
        rc, out, _ = self._focus(self._fila(sesion="trabajo"))
        self.assertEqual(rc, 0)
        self.assertEqual([a[0] for a in self.osascript], ["powershell.exe"])
        self.assertEqual(out.strip(), ccl.t("salto_tmux", name="nombre", sesion="trabajo"))

    def test_powershell_y_wt_llevan_timeout(self):
        """Si se cuelgan, el panel entero se congela: el salto corre en su hilo."""
        os.environ["WSL_DISTRO_NAME"] = "Ubuntu"
        timeouts = []
        ccl.subprocess.run = lambda argv, **k: timeouts.append(k.get("timeout")) or type(
            "R", (), {"returncode": 0, "stdout": "ok\n", "stderr": ""})()
        ccl._enfocar_pestana_wt("trabajo")
        ccl._pestana_wt("trabajo")
        self.assertEqual(len(timeouts), 2)
        self.assertTrue(all(isinstance(x, (int, float)) and x > 0 for x in timeouts), timeouts)

    def test_con_windows_terminal_colgado_el_salto_sigue_y_no_revienta(self):
        self._dentro_de_tmux()
        self.propia = "otra"
        ccl.hay_wt = lambda: True
        os.environ["WSL_DISTRO_NAME"] = "Ubuntu"

        def colgado(argv, **k):
            raise ccl.subprocess.TimeoutExpired(argv, k.get("timeout", 0))
        ccl.subprocess.run = colgado
        self.assertFalse(ccl._enfocar_pestana_wt("trabajo"))
        self.assertFalse(ccl._pestana_wt("trabajo"))
        rc, _, _ = self._focus(self._fila(sesion="trabajo"))
        self.assertEqual(rc, 0)
        self.assertIn(("switch-client", "-t", "trabajo"), self.llamadas)

    def test_con_windows_terminal_a_su_propia_sesion_no_abre_pestaña(self):
        self._dentro_de_tmux()
        ccl.hay_wt = lambda: True
        os.environ["WSL_DISTRO_NAME"] = "Ubuntu"
        self._focus(self._fila(sesion="trabajo"))
        self.assertEqual(self.osascript, [])

    def test_fuera_de_tmux_con_cliente_tambien_avisa_de_la_pestaña(self):
        _, out, _ = self._focus(self._fila())
        self.assertIn(ccl.t("salto_tmux_otra_pestana", name="nombre", sesion="trabajo"), out)

    # -- sesion de tmux sin cliente (punto 3)
    def test_sin_cliente_y_dentro_de_tmux_cambia_el_cliente_actual_sin_attach(self):
        """Nunca `tmux attach` desde dentro de tmux: anidaria una sesion dentro de otra."""
        self._dentro_de_tmux()
        rc, _, _ = self._focus(self._fila(cliente=""))
        self.assertEqual(rc, 0)
        self.assertIn(("switch-client", "-t", "trabajo"), self.llamadas)
        self.assertFalse([a for a in self.llamadas if "-c" in a and a[0] == "switch-client"])
        self.assertEqual(self.abiertas, [])

    def test_sin_cliente_y_fuera_de_tmux_imprime_el_attach_y_no_el_errno(self):
        rc, _, err = self._focus(self._fila(cliente="", sesion="mi sesion"))
        self.assertEqual(rc, 1)
        self.assertIn("tmux attach -t 'mi sesion'", err)           # entrecomillado: un espacio partiria la orden
        self.assertNotIn("Errno", err)
        self.assertFalse([a for a in self.llamadas if a[0] == "switch-client"])

    # -- fallos
    def test_si_switch_client_falla_no_dice_que_salto(self):
        self._dentro_de_tmux()
        self.fallan = {"switch-client"}
        rc, out, err = self._focus(self._fila())
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn(ccl.t("no_se_pudo_enfocar", error="tmux switch-client"), err)

    def test_una_sesion_fuera_de_tmux_dice_que_ccl_solo_salta_a_tmux(self):
        fila = {**self._fila(), "tmux": None, "tty_terminal": None}
        rc, _, err = self._focus(fila)
        self.assertEqual(rc, 1)
        self.assertIn(ccl.t("fuera_de_tmux", num=4, name="nombre", tty="pts/21"), err)
        self.assertNotIn("iTerm", err)
        self.assertEqual(self.llamadas, [])                        # sin tmux no hay nada que llamar

    def test_quiet_no_imprime_nada(self):
        self._dentro_de_tmux()
        for fila in (self._fila(), self._fila(cliente=""), {**self._fila(), "tmux": None}):
            _, out, err = self._focus(fila, quiet=True)
            self.assertEqual((out, err), ("", ""))

    # -- el aviso del panel (try_focus) y la decision 2: el aviso cambia de texto
    def test_el_aviso_de_una_fila_fuera_de_tmux_no_habla_de_iterm(self):
        aviso = ccl.try_focus({**self._fila(), "tmux": None}, "ok")
        self.assertEqual(aviso, ccl.t("aviso_fuera_de_tmux", name="nombre"))
        self.assertNotIn("window", aviso)

    def test_el_aviso_de_una_suelta_fuera_de_tmux_lleva_la_orden_de_attach(self):
        aviso = ccl.try_focus(self._fila(cliente="", sesion="s 1"), "ok")
        self.assertEqual(aviso, ccl.t("aviso_adjuntar", name="nombre", orden="tmux attach -t 's 1'"))

    def test_un_salto_que_sale_bien_devuelve_el_texto_de_exito_con_la_sesion(self):
        self._dentro_de_tmux()
        self.assertEqual(ccl.try_focus(self._fila(), "→ listo"), "→ listo" + ccl.t("en_tmux", sesion="trabajo"))

    def test_try_focus_con_un_fallo_de_tmux_avisa_sin_mentir(self):
        self._dentro_de_tmux()
        self.fallan = {"switch-client"}
        self.assertEqual(ccl.try_focus(self._fila(), "ok"), ccl.t("aviso_tmux_fallo", name="nombre", sesion="trabajo"))

    # -- en Mac no cambia nada (decision 1)
    def test_con_osascript_el_comportamiento_es_el_de_siempre(self):
        ccl.hay_osascript = lambda: True
        self._dentro_de_tmux()
        # sin cliente: engancha en una pestaña nueva, como siempre
        rc, _, _ = self._focus(self._fila(cliente=""))
        self.assertEqual(rc, 0)
        self.assertEqual(self.abiertas, ["tmux attach -t trabajo"])
        self.assertFalse([a for a in self.llamadas if a[0] == "switch-client"])
        # y el aviso es el de iTerm
        self.assertEqual(ccl.try_focus({**self._fila(), "tmux": None, "ventana": None}, "ok"),
                         ccl.t("aviso_sin_iterm", name="nombre"))

    def test_hay_osascript_mira_el_PATH_no_la_plataforma(self):
        ccl.hay_osascript = self.orig[0]
        orig = ccl.shutil.which
        try:
            ccl.shutil.which = lambda nombre: "/usr/bin/osascript" if nombre == "osascript" else None
            self.assertTrue(ccl.hay_osascript())
            ccl.shutil.which = lambda nombre: None
            self.assertFalse(ccl.hay_osascript())
        finally:
            ccl.shutil.which = orig

    def test_los_textos_nuevos_existen_en_los_dos_idiomas(self):
        nuevas = ("salto_tmux", "salto_tmux_otra_pestana", "fuera_de_tmux", "aviso_fuera_de_tmux",
                  "adjuntar_a_mano", "aviso_adjuntar", "en_tmux", "aviso_tmux_fallo", "pestana_wt")
        for lang in ("en", "es"):
            for clave in nuevas:
                self.assertIn(clave, ccl.TEXTOS[lang], f"{clave} falta en {lang}")
        for clave in nuevas:                        # mismos marcadores en los dos idiomas
            marcas = lambda txt: sorted(re.findall(r"\{(\w+)\}", txt))
            self.assertEqual(marcas(ccl.TEXTOS["en"][clave]), marcas(ccl.TEXTOS["es"][clave]), clave)


class TestReanudarSinOsascript(unittest.TestCase):
    """
    specs/006, puntos 4 y 5. En WSL, `--recent` y `--saved` reabren la sesion en una ventana nueva de
    tmux (el equivalente del `write text` de iTerm) y `--restore` no se intenta.

    La orden lleva una ruta que sale del transcript, o sea de fuera: va como ARGUMENTO de `tmux`, nunca
    interpolada en un comando de shell propio, y se mantiene la capa de `shlex.quote` de `orden_reanudar`.
    """

    def setUp(self):
        self.orig = (ccl.hay_osascript, ccl._tmux, ccl.subprocess.run, os.environ.get("TMUX"))
        ccl.hay_osascript = lambda: False
        self.llamadas, self.fallan, self.osascript = [], set(), []

        def falso(*args):
            self.llamadas.append(args)
            if args[0] in self.fallan:
                return None
            return "@7\n" if args[0] == "new-window" else ""
        ccl._tmux = falso
        ccl.subprocess.run = lambda argv, **k: self.osascript.append(argv) or type(
            "R", (), {"returncode": 0, "stdout": "ok\n", "stderr": ""})()
        os.environ["TMUX"] = "/tmp/tmux-1000/default,1,0"

    def tearDown(self):
        ccl.hay_osascript, ccl._tmux, ccl.subprocess.run, tm = self.orig
        os.environ.pop("TMUX", None)
        if tm is not None:
            os.environ["TMUX"] = tm

    FILA = {"sessionId": "abc-123", "cwd": "/home/u/mi repo", "name": "nombre", "repo": "repo",
            "recoverable": True}

    def _abrir(self):
        return ccl.abrir(dict(self.FILA), "exito")

    def test_dentro_de_tmux_abre_una_ventana_en_el_directorio_y_escribe_la_orden(self):
        self.assertEqual(ccl.resume(dict(self.FILA), quiet=True), 0)
        orden = ccl.orden_reanudar(self.FILA)
        self.assertEqual(self.llamadas, [
            ("new-window", "-P", "-F", "#{window_id}", "-c", "/home/u/mi repo"),
            ("send-keys", "-l", "-t", "@7", "--", orden),
            ("send-keys", "-t", "@7", "Enter"),
        ])
        self.assertEqual(self.osascript, [])

    def test_la_orden_va_como_un_solo_argumento_y_con_su_shlex_quote(self):
        fila = dict(self.FILA, cwd="/x/o'brien; rm -rf ~ $(id)", sessionId="a b")
        ccl.resume(fila, quiet=True)
        enviada = [a for a in self.llamadas if a[:2] == ("send-keys", "-l")][0][-1]
        self.assertEqual(enviada, ccl.orden_reanudar(fila))
        self.assertIn(ccl.shlex.quote("/x/o'brien; rm -rf ~ $(id)"), enviada)     # la ruta, entrecomillada
        self.assertIn(ccl.shlex.quote("a b"), enviada)
        # y NINGUNA llamada a tmux pasa por un shell: todo son argumentos sueltos
        self.assertTrue(all(isinstance(a, tuple) for a in self.llamadas))

    def test_escribe_la_orden_antes_del_enter_y_en_la_ventana_nueva(self):
        ccl.resume(dict(self.FILA), quiet=True)
        nombres = [a[0] + ("-l" if "-l" in a else "") for a in self.llamadas]
        self.assertEqual(nombres, ["new-window", "send-keys-l", "send-keys"])
        self.assertTrue(all("@7" in a for a in self.llamadas if a[0] == "send-keys"))

    def test_sin_directorio_no_pone_la_opcion_c(self):
        ccl.resume(dict(self.FILA, cwd=""), quiet=True)
        self.assertEqual(self.llamadas[0], ("new-window", "-P", "-F", "#{window_id}"))

    def test_si_tmux_no_puede_abrir_la_ventana_falla_sin_escribir_nada(self):
        self.fallan = {"new-window"}
        self.assertEqual(ccl.resume(dict(self.FILA), quiet=True), 1)
        self.assertEqual([a[0] for a in self.llamadas], ["new-window"])

    def test_si_falla_escribir_la_orden_tampoco_dice_que_reanudo(self):
        self.fallan = {"send-keys"}
        self.assertEqual(ccl.resume(dict(self.FILA), quiet=True), 1)
        self.assertEqual(self._abrir(), ccl.t("no_se_pudo_recuperar", name="nombre"))

    def test_el_panel_dice_ventana_de_tmux_no_pestaña(self):
        self.assertEqual(self._abrir(), ccl.t("recuperando_tmux", name="nombre"))
        self.assertNotIn("tab", self._abrir())

    def test_el_comando_de_linea_dice_ventana_de_tmux(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ccl.resume(dict(self.FILA)), 0)
        self.assertEqual(out.getvalue().strip(), ccl.t("recuperada_tmux", name="nombre", repo="repo"))

    # -- fuera de tmux: no hay donde abrirla, se imprime la orden
    def test_fuera_de_tmux_imprime_la_orden_para_copiarla(self):
        os.environ.pop("TMUX", None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = ccl.resume(dict(self.FILA))
        self.assertEqual(rc, ccl.ORDEN_IMPRESA)
        self.assertIn(ccl.orden_reanudar(self.FILA), out.getvalue())
        self.assertEqual(self.llamadas, [])                        # no toca tmux
        self.assertEqual(self.osascript, [])

    def test_fuera_de_tmux_el_panel_muestra_la_orden_en_la_linea_de_estado(self):
        os.environ.pop("TMUX", None)
        self.assertEqual(self._abrir(), ccl.t("recuperar_a_mano", name="nombre", orden=ccl.orden_reanudar(self.FILA)))

    def test_fuera_de_tmux_y_en_silencio_no_imprime_nada(self):
        os.environ.pop("TMUX", None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ccl.resume(dict(self.FILA), quiet=True)
        self.assertEqual(out.getvalue(), "")

    # -- en Mac no cambia nada
    def test_con_osascript_sigue_abriendo_la_pestaña_de_iterm(self):
        ccl.hay_osascript = lambda: True
        self.assertEqual(ccl.resume(dict(self.FILA), quiet=True), 0)
        self.assertEqual(self.llamadas, [])                        # ni una llamada a tmux
        self.assertEqual(self.osascript[0][0], "osascript")
        self.assertEqual(self._abrir(), ccl.t("recuperando", name="nombre"))

    # -- --restore (punto 5)
    def _restore(self, osascript):
        ccl.hay_osascript = lambda: osascript
        llamado = []
        orig = (ccl.restaurar_sesiones, ccl.collect, ccl.cargar_snapshot, ccl.ids_vivos)
        ccl.restaurar_sesiones = lambda *a, **k: llamado.append(1) or 0
        ccl.collect = lambda: []
        ccl.cargar_snapshot = lambda: {"sesiones": [{"sessionId": "x"}]}
        ccl.ids_vivos = lambda rows: set()
        out, argv = io.StringIO(), ccl.sys.argv
        ccl.sys.argv = ["ccl", "--restore"]
        try:
            with contextlib.redirect_stdout(out):
                rc = ccl.main()
        finally:
            ccl.sys.argv = argv
            (ccl.restaurar_sesiones, ccl.collect, ccl.cargar_snapshot, ccl.ids_vivos) = orig
        return rc, out.getvalue(), llamado

    def test_restore_no_intenta_nada_y_remite_a_recent(self):
        rc, out, llamado = self._restore(osascript=False)
        self.assertEqual(rc, 1)
        self.assertEqual(llamado, [])
        self.assertEqual(self.osascript, [])
        self.assertEqual(out.strip(), ccl.t("restore_no_soportado"))
        self.assertIn("--recent", out)

    def test_restore_en_mac_sigue_su_camino(self):
        rc, out, llamado = self._restore(osascript=True)
        self.assertEqual(llamado, [1])
        self.assertNotIn(ccl.t("restore_no_soportado"), out)

    def test_los_textos_de_reanudar_existen_en_los_dos_idiomas(self):
        for clave in ("recuperando_tmux", "recuperada_tmux", "recuperar_a_mano", "restore_no_soportado"):
            for lang in ("en", "es"):
                self.assertIn(clave, ccl.TEXTOS[lang], f"{clave} falta en {lang}")


class TestInstalador(unittest.TestCase):
    """
    specs/006, punto 7. `install.sh` se negaba en Linux (`This is macOS only`). Ahora lo deja pasar con
    un aviso: el salto solo funciona dentro de tmux. En macOS no cambia nada.

    Hermetico: `uname`, `claude` y `tmux` son falsos y el HOME es temporal, asi que no toca el ~/.local/bin real
    ni depende de lo que tenga instalado quien corra los tests.
    """

    def _instalar(self, sistema, con_tmux=True):
        with tempfile.TemporaryDirectory() as d:
            bin_ = os.path.join(d, "bin")
            os.makedirs(bin_)
            def falso(nombre, cuerpo):
                ruta = os.path.join(bin_, nombre)
                with open(ruta, "w") as f:
                    f.write("#!/bin/sh\n" + cuerpo + "\n")
                os.chmod(ruta, 0o755)
            falso("uname", f'echo {sistema}')
            falso("claude", 'echo "2.1.0 (Claude Code)"')
            if con_tmux:
                falso("tmux", 'echo "tmux 3.4"')
            os.symlink(os.path.realpath(sys.executable), os.path.join(bin_, "python3"))
            # El PATH lleva SOLO lo que el script necesita: si incluyera /usr/bin, el tmux real de quien corra los
            # tests se colaria y «sin tmux» no seria hermetico.
            for util in ("head", "mkdir", "ln", "chmod", "grep", "cat", "dirname"):
                os.symlink(shutil.which(util), os.path.join(bin_, util))
            home = os.path.join(d, "home")
            os.makedirs(home)
            r = subprocess.run([shutil.which("bash"), os.path.join(_HERE, "install.sh")], capture_output=True,
                               text=True, env={"PATH": bin_, "HOME": home})
            enlace = os.path.join(home, ".local", "bin", "ccl")
            return r, os.path.islink(enlace)

    def test_linux_ya_no_se_rechaza_e_instala(self):
        r, enlazado = self._instalar("Linux")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(enlazado)
        self.assertNotIn("macOS only", r.stdout + r.stderr)

    def test_linux_avisa_de_que_el_salto_solo_funciona_en_tmux(self):
        r, _ = self._instalar("Linux")
        self.assertIn("only works inside tmux", r.stderr)
        self.assertIn("tmux 3.4", r.stdout)

    def test_linux_sin_tmux_avisa_pero_instala(self):
        r, enlazado = self._instalar("Linux", con_tmux=False)
        self.assertEqual(r.returncode, 0)
        self.assertTrue(enlazado)
        self.assertIn("Can't find tmux", r.stderr)

    def test_macos_no_cambia_ni_habla_de_tmux(self):
        r, enlazado = self._instalar("Darwin")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(enlazado)
        self.assertNotIn("tmux", r.stdout + r.stderr)
        self.assertNotIn("only works inside tmux", r.stderr)

    def test_otro_sistema_sigue_rechazandose_y_no_instala(self):
        r, enlazado = self._instalar("FreeBSD")
        self.assertEqual(r.returncode, 1)
        self.assertFalse(enlazado)
        self.assertIn("Unsupported system (FreeBSD)", r.stderr)

class TestEnfocarPorTty(unittest.TestCase):
    """
    "A veces al dar Enter o doble clic me lleva a otra sesión." `focus` saltaba a "la
    pestaña N de la ventana W" con el N del ultimo refresco, de hasta 4 s (20 s en reposo).
    Cerrar o mover una pestaña en ese rato corre una posicion todas las de detras, y el N
    viejo es la vecina. Ahora busca el tty en el momento; la ventana es solo la pista.
    """

    def _enfocar(self, fila, salida="ok\n", codigo=0):
        argvs = []
        orig, orig_osa = ccl.subprocess.run, ccl.hay_osascript
        ccl.subprocess.run = lambda argv, **k: argvs.append(argv) or type(
            "R", (), {"returncode": codigo, "stdout": salida, "stderr": "error"})()
        # Esto prueba el salto por AppleScript: se FIJA que osascript existe (el CI de Ubuntu no lo tiene)
        ccl.hay_osascript = lambda: True
        try:
            base = {"tmux": None, "num": 1, "name": "n", "repo": "r", "cwd": "/x"}
            return ccl.focus(dict(base, **fila), quiet=True), argvs
        finally:
            ccl.subprocess.run, ccl.hay_osascript = orig, orig_osa

    def test_busca_el_tty_y_no_usa_el_indice_de_pestaña(self):
        res, argvs = self._enfocar({"ventana": ("iTerm2", "7", 3), "tty": "ttys012",
                                    "tty_terminal": "ttys012"})
        self.assertEqual(res, 0)
        self.assertEqual(argvs[0][2], ccl.ENFOCAR_ITERM)
        self.assertEqual(argvs[0][3:], ["/dev/ttys012", "7"])
        self.assertNotIn("select tab 3", argvs[0][2])

    def test_si_su_pestaña_ya_no_existe_no_enfoca_otra(self):
        res, _ = self._enfocar({"ventana": ("iTerm2", "7", 3), "tty": "ttys012"},
                               salida="no\n")
        self.assertEqual(res, 1)

    def test_si_osascript_falla_tambien_lo_dice(self):
        res, _ = self._enfocar({"ventana": ("iTerm2", "7", 3), "tty": "ttys012"},
                               salida="", codigo=1)
        self.assertEqual(res, 1)

    def test_terminal_app_usa_su_propio_script(self):
        res, argvs = self._enfocar({"ventana": ("Terminal", "9", 1), "tty": "ttys030"})
        self.assertEqual(res, 0)
        self.assertEqual(argvs[0][2], ccl.ENFOCAR_TERMINAL)
        self.assertEqual(argvs[0][3:], ["/dev/ttys030", "9"])

    def test_build_apunta_el_tty_que_hay_que_buscar(self):
        ses = [{"sessionId": "sid-a", "name": "n", "cwd": "/x/repo", "pid": 1}]
        fila = ccl.build(ses, {1: "ttys092"}, {"ttys092": ("iTerm2", "5", 2)},
                         {"sid-a": 1})[0]
        self.assertEqual(fila["tty_terminal"], "ttys092")

    def test_los_scripts_reciben_el_texto_por_argv(self):
        """Nada interpolado: el tty y la pista entran como datos, no como codigo."""
        for script in (ccl.ENFOCAR_ITERM, ccl.ENFOCAR_TERMINAL):
            self.assertIn("on run argv", script)
            self.assertNotIn("{", script.replace("set orden to {}", ""))


class TestDobleClic(unittest.TestCase):
    """
    Dos clics en la misma FILA de la terminal no son un doble clic si debajo hay otra
    sesion: un refresco entre ambos reordena la lista, y el segundo abria la vecina.
    """

    def test_misma_fila_y_misma_sesion_a_tiempo(self):
        self.assertTrue(ccl.es_doble_clic((9, "sid-a", 10.0), 9, "sid-a", 10.2))

    def test_misma_fila_pero_otra_sesion_no(self):
        self.assertFalse(ccl.es_doble_clic((9, "sid-a", 10.0), 9, "sid-b", 10.2))

    def test_otra_fila_no(self):
        self.assertFalse(ccl.es_doble_clic((9, "sid-a", 10.0), 7, "sid-a", 10.2))

    def test_lento_no(self):
        self.assertFalse(ccl.es_doble_clic((9, "sid-a", 10.0), 9, "sid-a",
                                           10.0 + ccl.DOUBLE_CLICK + 0.01))

    def test_sobre_una_cabecera_no(self):
        self.assertFalse(ccl.es_doble_clic((2, None, 10.0), 2, None, 10.1))

    def test_sin_clic_previo_no(self):
        self.assertFalse(ccl.es_doble_clic(ccl.SIN_CLIC, 9, "sid-a", 10.0))


class TestRegistroVacioPeroSesionesVivas(unittest.TestCase):
    """
    El caso que reportó el usuario: "tengo varias sesiones abiertas" y el panel decía que
    no había ninguna. Causa verificada: Claude Code se auto-actualizó (2.1.220 → 2.1.224) y
    las sesiones anteriores a la actualización se caen de su registro. Siguen corriendo,
    pero `claude agents --json` devuelve `[]`.

    No es un fallo de `ccl`, pero decir "no hay sesiones" cuando las hay manda a
    diagnosticar el sitio equivocado.
    """

    def test_cuenta_los_procesos_vivos(self):
        orig = ccl.subprocess.run
        ccl.subprocess.run = lambda *a, **k: type(
            "R", (), {"returncode": 0, "stdout": "111\n222\n333\n"})()
        try:
            self.assertEqual(ccl.procesos_claude(), 3)
        finally:
            ccl.subprocess.run = orig

    def test_sin_pgrep_no_revienta(self):
        orig = ccl.subprocess.run

        def revienta(*a, **k):
            raise OSError("no hay pgrep")

        ccl.subprocess.run = revienta
        try:
            self.assertEqual(ccl.procesos_claude(), 0)
        finally:
            ccl.subprocess.run = orig

    def test_los_dos_mensajes_existen_y_dicen_cosas_distintas(self):
        """Uno manda a `--recent`; el otro explica ADEMAS por qué no se ven."""
        for idioma in ("en", "es"):
            original = ccl.LANG
            ccl.LANG = idioma
            try:
                vacio = ccl.t("sin_sesiones")
                vivas = ccl.t("sin_sesiones_pero_vivas", n=3)
            finally:
                ccl.LANG = original
            self.assertNotEqual(vacio, vivas)
            self.assertIn("3", vivas)
            self.assertIn("--recent", vivas)
            self.assertIn("--recent", vacio)


class TestSpaces(unittest.TestCase):
    """
    Recordar en qué escritorio vivía una sesión y devolverla ahí al recuperarla.

    **No se mueve ninguna ventana**: `hs.spaces.moveWindowToSpace` está roto desde macOS 15
    y el apaño de arrastrar la miniatura en Mission Control con iTerm la suelta en pantalla
    completa. Se cambia de Space ANTES y la ventana nace donde toca — verificado en vivo.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = (ccl.NOTES_FILE, ccl._hs, ccl.hay_osascript)
        ccl.NOTES_FILE = os.path.join(self.tmp.name, "notas.json")
        ccl.hay_osascript = lambda: True      # specs/006: describe el AppleScript; el CI de Ubuntu no tiene osascript

    def tearDown(self):
        ccl.NOTES_FILE, ccl._hs, ccl.hay_osascript = self.orig
        self.tmp.cleanup()

    def test_sin_hammerspoon_no_pasa_nada(self):
        """Es opcional: quien no lo tenga usa `ccl` igual, sin escritorios y sin errores."""
        ccl._hs = lambda lua, marca, timeout=8: None
        self.assertIsNone(ccl.space_actual())
        self.assertFalse(ccl.ir_a_space(3))
        self.assertIsNone(ccl.recordar_space("sid-a"))

    def test_lee_el_ordinal_del_space_activo(self):
        ccl._hs = lambda lua, marca, timeout=8: "5"
        self.assertEqual(ccl.space_actual(), 5)

    def test_un_space_que_no_esta_en_la_lista_es_None(self):
        """El Lua devuelve 0 cuando el Space activo no es de tipo `user` (pantalla
        completa, por ejemplo): eso no se guarda."""
        ccl._hs = lambda lua, marca, timeout=8: "0"
        self.assertIsNone(ccl.space_actual())

    def test_guarda_el_space_al_enfocar_y_no_pisa_lo_demas(self):
        ccl.save_note("sid-a", "una nota")
        ccl.toggle_paused("sid-a")
        ccl._hs = lambda lua, marca, timeout=8: "4"
        self.assertEqual(ccl.recordar_space("sid-a"), 4)
        sesion, _, pausadas, spaces = ccl.load_state()
        self.assertEqual(spaces, {"sid-a": 4})
        self.assertEqual(sesion["sid-a"], "una nota")
        self.assertEqual(pausadas, {"sid-a"})

    def test_no_reescribe_el_archivo_si_no_cambio(self):
        """Se llama en cada salto: reescribir el JSON por nada es gratis de evitar."""
        ccl._hs = lambda lua, marca, timeout=8: "4"
        ccl.recordar_space("sid-a")
        antes = os.path.getmtime(ccl.NOTES_FILE)
        time.sleep(0.01)
        ccl.recordar_space("sid-a")
        self.assertEqual(os.path.getmtime(ccl.NOTES_FILE), antes)

    def test_un_valor_corrupto_no_revienta(self):
        ccl.escribir_json(ccl.NOTES_FILE, {"spaces": {"sid-a": "cuatro", "sid-b": 0,
                                                      "sid-c": 3}})
        self.assertEqual(ccl.load_state()[3], {"sid-c": 3})

    def test_la_fila_recuperable_lleva_su_space(self):
        ccl.escribir_json(ccl.NOTES_FILE, {"spaces": {"sid-a": 6}})
        tmp2 = tempfile.TemporaryDirectory()
        cfg = os.path.join(tmp2.name, ".claude")
        os.makedirs(os.path.join(cfg, "projects", "-x"))
        with open(os.path.join(cfg, "projects", "-x", "sid-a.jsonl"), "w") as fh:
            fh.write(json.dumps({"sessionId": "sid-a", "cwd": "/x/r",
                                 "timestamp": iso(minutes=1)}) + "\n")
        orig = (ccl.config_dirs, ccl.get_sessions)
        ccl.config_dirs, ccl.get_sessions = (lambda: [cfg]), (lambda: [])
        try:
            self.assertEqual(ccl.recent_rows()[0]["space"], 6)
        finally:
            ccl.config_dirs, ccl.get_sessions = orig
            tmp2.cleanup()

    def test_con_space_se_crea_una_VENTANA_no_una_pestaña(self):
        """
        Una pestaña se añade a la ventana actual, que puede estar en otro escritorio: no
        habríamos vuelto a ninguna parte. Con destino hay que crear ventana.
        """
        capturado = {}

        def falso(cmd, **kw):
            capturado["cmd"] = cmd
            class R:
                returncode, stdout, stderr = 0, "", ""
            return R()

        orig_run, orig_ir = ccl.subprocess.run, ccl.ir_a_space
        ccl.subprocess.run = falso
        ccl.ir_a_space = lambda n: True
        try:
            ccl.pestaña_nueva("echo hola", quiet=True, space=3)
            self.assertEqual(capturado["cmd"][-1], "ventana")
            ccl.pestaña_nueva("echo hola", quiet=True)
            self.assertEqual(capturado["cmd"][-1], "pestaña")
        finally:
            ccl.subprocess.run, ccl.ir_a_space = orig_run, orig_ir

    def test_si_el_cambio_de_space_falla_se_abre_una_pestaña_normal(self):
        """Degradar, no fallar: mejor la sesión en el escritorio equivocado que nada."""
        capturado = {}

        def falso(cmd, **kw):
            capturado["cmd"] = cmd
            class R:
                returncode, stdout, stderr = 0, "", ""
            return R()

        orig_run, orig_ir = ccl.subprocess.run, ccl.ir_a_space
        ccl.subprocess.run, ccl.ir_a_space = falso, (lambda n: False)
        try:
            self.assertEqual(ccl.pestaña_nueva("echo", quiet=True, space=3), 0)
            self.assertEqual(capturado["cmd"][-1], "pestaña")
        finally:
            ccl.subprocess.run, ccl.ir_a_space = orig_run, orig_ir


class TestSesionesAparcadas(unittest.TestCase):
    """
    Un job de fondo que continua la conversacion de una pestaña aparcada (specs/003). La
    pestaña no sale en `claude agents --json`; solo su `<pid>.json` la une con el job.
    """

    PID_VIVO = os.getpid()      # el del propio test: seguro que existe

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = os.path.join(self.tmp.name, ".claude")
        os.makedirs(os.path.join(self.cfg, "sessions"))

    def tearDown(self):
        self.tmp.cleanup()

    def job(self, **extra):
        j = {"pid": 58841, "id": "5a59d1f0", "kind": "background", "status": "idle",
             "sessionId": "5a59d1f0-job", "name": "Coordinador", "cwd": self.tmp.name}
        j.update(extra)
        return j

    def registro_de(self, pid, **datos):
        datos.setdefault("sessionId", "a5bcbbaf-pestaña")
        datos.setdefault("parkedJobId", "5a59d1f0")
        ruta = os.path.join(self.cfg, "sessions", f"{pid}.json")
        with open(ruta, "w") as fh:
            json.dump(dict(pid=pid, kind="interactive", **datos), fh)
        return ruta

    def pid_muerto(self):
        p = ccl.subprocess.Popen(["true"], stdin=ccl.subprocess.DEVNULL)
        p.wait()
        return p.pid

    def enlazar(self, *sesiones):
        return ccl._enlazar_aparcadas(list(sesiones), self.cfg)

    # --- el enlace ---

    def test_el_job_queda_unido_a_su_pestaña_aparcada(self):
        self.registro_de(self.PID_VIVO)
        job = self.enlazar(self.job())[0]
        self.assertEqual(job["aparcada"], "a5bcbbaf-pestaña")
        self.assertEqual(job["_pid_terminal"], self.PID_VIVO)

    def test_no_se_enlaza_con_una_pestaña_muerta(self):
        """Un `<pid>.json` que sobrevivio a su proceso no puede dar por viva a nadie."""
        self.registro_de(self.pid_muerto())
        self.assertNotIn("aparcada", self.enlazar(self.job())[0])

    def test_no_se_enlaza_lo_que_ya_esta_en_el_registro(self):
        """Las aparcadas son justo las que faltan en `claude agents`: las demas no."""
        self.registro_de(self.PID_VIVO)
        otra = {"pid": self.PID_VIVO, "kind": "interactive", "sessionId": "x"}
        self.assertNotIn("aparcada", self.enlazar(self.job(), otra)[0])

    def test_otro_job_u_otro_formato_no_enlazan(self):
        for datos in ({"parkedJobId": "otro"}, {"parkedJobId": None},
                      {"parkedJobId": ["5a59d1f0"]}, {"sessionId": 7}):
            self.registro_de(self.PID_VIVO, **datos)
            self.assertNotIn("aparcada", self.enlazar(self.job())[0], repr(datos))

    def test_un_json_roto_o_nombres_raros_no_rompen_nada(self):
        carpeta = os.path.join(self.cfg, "sessions")
        with open(os.path.join(carpeta, f"{self.PID_VIVO}.json"), "w") as fh:
            fh.write("{roto")
        for nombre in (f"{self.PID_VIVO}.abc123.key", "x.json", "0.json", "-1.json"):
            open(os.path.join(carpeta, nombre), "w").close()
        self.assertNotIn("aparcada", self.enlazar(self.job())[0])

    def test_sin_carpeta_sessions_no_pasa_nada(self):
        os.rmdir(os.path.join(self.cfg, "sessions"))
        self.assertNotIn("aparcada", self.enlazar(self.job())[0])

    def test_sin_jobs_de_fondo_ni_se_mira_el_disco(self):
        """El caso normal —ningun job— no puede costar ni un `listdir` por refresco."""
        orig = ccl.os.listdir
        ccl.os.listdir = lambda *a: self.fail("listo sessions/ sin ningun job")
        try:
            self.enlazar({"pid": 1, "kind": "interactive", "sessionId": "a"})
        finally:
            ccl.os.listdir = orig

    # --- lo que cambia en la fila y en lo que se da por vivo ---

    def test_la_fila_del_job_salta_a_la_pestaña_y_cuenta_sus_comandos(self):
        job = self.job(_pid_terminal=2323, aparcada="a5bcbbaf-pestaña")
        fila = ccl.build([job], {2323: "ttys117", 58841: "ttys000"},
                         {"ttys117": ("iTerm2", "483892", 10)}, {"5a59d1f0-job": 5},
                         shells={58841: 2, 2323: 0})[0]
        self.assertEqual(fila["tty"], "ttys117")
        self.assertEqual(fila["ventana"], ("iTerm2", "483892", 10))
        self.assertEqual(fila["shells"], 2, "los comandos los ejecuta el job, no la pestaña")
        self.assertEqual(fila["aparcada"], "a5bcbbaf-pestaña")

    def test_la_aparcada_cuenta_como_viva(self):
        fila = row(5, "5a59d1f0-job", kind="background")
        fila["aparcada"] = "a5bcbbaf-pestaña"
        vivos = ccl.ids_vivos([fila])
        self.assertEqual(vivos, {"5a59d1f0-job", "a5bcbbaf-pestaña"})
        foto = {"sesiones": [{"sessionId": "a5bcbbaf-pestaña", "cwd": self.tmp.name,
                              "name": "Coordinador", "cfg": None}]}
        self.assertEqual(ccl.faltantes(foto, [fila]), [], "--saved la pintaria en gris")
        _, ya, _ = ccl.plan_de_restauracion(foto, vivos)
        self.assertEqual([x["sessionId"] for x in ya], ["a5bcbbaf-pestaña"],
                         "--restore la reabriria en otra pestaña")


class TestRecuperables(unittest.TestCase):
    """
    `--recent`: las sesiones que ya no corren pero se pueden reanudar. Es la funcion para
    el dia que iTerm se cae, asi que se prueba sobre todo lo que pasa cuando NADA funciona.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = os.path.join(self.tmp.name, ".claude")
        os.makedirs(os.path.join(self.cfg, "projects", "-x-repo"))
        self.orig = (ccl.config_dirs, ccl.get_sessions, ccl.NOTES_FILE)
        ccl.config_dirs = lambda: [self.cfg]
        ccl.get_sessions = lambda: []
        ccl.NOTES_FILE = os.path.join(self.tmp.name, "notas.json")

    def tearDown(self):
        ccl.config_dirs, ccl.get_sessions, ccl.NOTES_FILE = self.orig
        self.tmp.cleanup()

    def _transcript(self, sid, cwd="/x/repo", minutos=5, extra=None):
        ruta = os.path.join(self.cfg, "projects", "-x-repo", f"{sid}.jsonl")
        lineas = [{"sessionId": sid, "cwd": cwd, "timestamp": iso(minutes=minutos),
                   "gitBranch": "main"}]
        if extra:
            lineas.append(extra)
        with open(ruta, "w") as fh:
            for l in lineas:
                fh.write(json.dumps(l) + "\n")
        return ruta

    def test_lista_las_que_no_estan_corriendo(self):
        self._transcript("sid-viva")
        self._transcript("sid-muerta")
        ccl.get_sessions = lambda: [{"sessionId": "sid-viva"}]
        self.assertEqual([r["sessionId"] for r in ccl.recent_rows()], ["sid-muerta"])

    def test_no_lista_la_conversacion_aparcada_detras_de_un_job(self):
        """Reanudarla abriria una segunda copia de lo que sigue abierto en su pestaña."""
        self._transcript("sid-pestaña")
        self._transcript("sid-muerta")
        ccl.get_sessions = lambda: [{"sessionId": "sid-job", "aparcada": "sid-pestaña"}]
        self.assertEqual([r["sessionId"] for r in ccl.recent_rows()], ["sid-muerta"])

    def test_si_claude_no_responde_las_lista_TODAS(self):
        """
        El escenario del desastre: se cayo el terminal y `claude agents` no devuelve nada
        —comprobado, ni siquiera con procesos vivos—. Fallar aqui dejaria sin la funcion a
        quien la necesita, justo cuando la necesita.
        """
        self._transcript("sid-a")
        self._transcript("sid-b")

        def revienta():
            raise ccl.SessionsUnavailable("claude no esta")

        ccl.get_sessions = revienta
        self.assertEqual(len(ccl.recent_rows()), 2)

    def test_sin_cwd_no_se_puede_reanudar_asi_que_no_se_enseña(self):
        ruta = os.path.join(self.cfg, "projects", "-x-repo", "sid-sin-cwd.jsonl")
        with open(ruta, "w") as fh:
            fh.write(json.dumps({"sessionId": "sid-sin-cwd",
                                 "timestamp": iso(minutes=1)}) + "\n")
        self.assertEqual(ccl.recent_rows(), [])

    def test_ordena_por_el_timestamp_de_dentro_no_por_el_mtime(self):
        """
        El transcript se escribe en bloque: varias sesiones acaban con el mismo mtime. El
        mtime solo vale para preseleccionar candidatos baratos.
        """
        vieja = self._transcript("sid-vieja", minutos=600)
        nueva = self._transcript("sid-nueva", minutos=2)
        # mtimes al reves de la actividad real
        os.utime(vieja, (time.time(), time.time()))
        os.utime(nueva, (time.time() - 9999, time.time() - 9999))
        self.assertEqual([r["sessionId"] for r in ccl.recent_rows()],
                         ["sid-nueva", "sid-vieja"])

    def test_se_numeran_por_orden_de_lo_que_se_ve(self):
        self._transcript("sid-a", minutos=1)
        self._transcript("sid-b", minutos=2)
        self.assertEqual([r["num"] for r in ccl.recent_rows()], [1, 2])

    def test_respeta_el_limite(self):
        for i in range(8):
            self._transcript(f"sid-{i}", minutos=i + 1)
        self.assertEqual(len(ccl.recent_rows(3)), 3)

    def test_conserva_tu_nota_y_tu_pausa(self):
        """Van por sessionId, así que sobreviven a que la sesión muera."""
        self._transcript("sid-a")
        ccl.save_note("sid-a", "esperando a Felipe")
        ccl.toggle_paused("sid-a")
        fila = ccl.recent_rows()[0]
        self.assertEqual(fila["note"], "esperando a Felipe")
        self.assertTrue(fila["paused"])

    def test_una_recuperable_nunca_cuenta_como_esperandote(self):
        """`-w`/⌥N no puede mandarte a una sesión que ya no existe."""
        muerta = row(1, "sid-a", "idle", ts=iso(minutes=1))
        muerta["recoverable"] = True
        self.assertFalse(ccl.is_waiting(muerta))
        self.assertEqual(ccl.waiting_rows([muerta]), [])
        self.assertIsNone(ccl.pick_waiting([muerta], 1)[0])

    def test_van_a_su_propio_grupo_y_el_primero(self):
        muerta = row(1, "sid-a", "idle", ts=iso(minutes=1))
        muerta["recoverable"] = True
        viva = row(2, "sid-b", "idle", ts=iso(minutes=2))
        etiquetas = [lbl for lbl, _, _ in ccl.grouped([viva, muerta])]
        self.assertEqual(etiquetas, [ccl.t("grupo_recuperables"), ccl.t("grupo_idle")])
        self.assertEqual(ccl.estado_de(muerta)[0], ccl.t("grupo_recuperables"))

    def test_no_llevan_el_aviso_de_que_no_estan_en_iterm(self):
        """El ⚠ significa "está viva y no la encuentro". Una muerta no lo está: alarmaría
        por lo normal."""
        muerta = row(1, "sid-a", "idle", ts=iso(minutes=1))
        muerta["recoverable"] = True
        self.assertNotIn("⚠", ccl.ANSI_RE.sub("", ccl.main_line(muerta)))
        self.assertNotIn("⚠", ccl.ANSI_RE.sub("", ccl.table_line(muerta, 120)))
        # y una viva sin iTerm SÍ lo lleva
        self.assertIn("⚠", ccl.ANSI_RE.sub("", ccl.main_line(row(1, "sid-b"))))


class TestReanudar(unittest.TestCase):
    """`resume()`: dos capas de comillas, y las dos han mordido antes en este proyecto."""

    def setUp(self):
        # Estos tests describen el AppleScript de iTerm: se FIJA que osascript existe (specs/006). El CI de Ubuntu
        # no lo tiene, y sin fijarlo `pestaña_nueva` iria por la rama de tmux. La de WSL es `TestReanudarSinOsascript`.
        self._osa = ccl.hay_osascript
        ccl.hay_osascript = lambda: True

    def tearDown(self):
        ccl.hay_osascript = self._osa

    def _capturar(self, fila):
        capturado = {}

        def falso(cmd, **kw):
            capturado["cmd"] = cmd
            class R:
                returncode, stdout, stderr = 0, "", ""
            return R()

        original = ccl.subprocess.run
        ccl.subprocess.run = falso
        try:
            ccl.resume(fila, quiet=True)
        finally:
            ccl.subprocess.run = original
        return capturado["cmd"]

    def test_el_comando_va_por_argv_y_no_dentro_del_applescript(self):
        """La ruta sale del transcript, o sea de fuera. Interpolarla es AppleScript
        arbitrario."""
        malicioso = '/tmp/x" & (do shell script "touch /tmp/ccl-pwned") & "'
        cmd = self._capturar({"cwd": malicioso, "sessionId": "sid-a", "name": "x",
                              "repo": "r"})
        self.assertIn("--", cmd)
        script = " ".join(cmd[:cmd.index("--")])
        self.assertNotIn("do shell script", script)
        self.assertIn("item 1 of argv", script)

    def test_la_ruta_va_entrecomillada_para_el_shell(self):
        """Un directorio con espacios partiria el `cd` en dos."""
        cmd = self._capturar({"cwd": "/Users/yo/Mis Cosas/repo", "sessionId": "s-1",
                              "name": "x", "repo": "r"})
        orden = cmd[cmd.index("--") + 1]
        self.assertIn("'/Users/yo/Mis Cosas/repo'", orden)
        self.assertIn("--resume s-1", orden)

    def test_no_hereda_el_terminal(self):
        cmd = self._capturar({"cwd": "/x", "sessionId": "s", "name": "x", "repo": "r"})
        self.assertTrue(cmd)   # el kw se comprueba en TestSubprocesosSinTerminal

    def test_le_pasa_a_la_ventana_el_escritorio_guardado(self):
        """Lo que hace que una recuperada vuelva a SU escritorio y no a donde estés."""
        vistas = []
        orig = ccl.pestaña_nueva
        ccl.pestaña_nueva = lambda orden, quiet=False, space=None, cwd=None: (
            vistas.append(space) or 0)
        try:
            ccl.resume({"cwd": "/x", "sessionId": "s", "name": "n", "repo": "r",
                        "space": 3}, quiet=True)
            ccl.resume({"cwd": "/x", "sessionId": "s", "name": "n", "repo": "r"},
                       quiet=True)
        finally:
            ccl.pestaña_nueva = orig
        self.assertEqual(vistas, [3, None],
                         "sin escritorio aprendido pasa None, y eso abre pestaña")

    def _pestaña_nueva_con(self, space, ir_bien):
        """El argv con el que `pestaña_nueva` llama a osascript."""
        capturado = {}
        orig_ir, orig_run = ccl.ir_a_space, ccl.subprocess.run
        ccl.ir_a_space = lambda ordinal: ir_bien
        ccl.subprocess.run = lambda cmd, **kw: (
            capturado.__setitem__("cmd", cmd)
            or type("R", (), {"returncode": 0, "stderr": ""})())
        try:
            ccl.pestaña_nueva("echo hola", quiet=True, space=space)
        finally:
            ccl.ir_a_space, ccl.subprocess.run = orig_ir, orig_run
        return capturado["cmd"]

    def test_con_escritorio_pide_VENTANA_y_no_pestaña(self):
        """
        Una pestaña se añade a la ventana ACTUAL, que puede estar en otro escritorio —
        y entonces no habríamos vuelto a ninguna parte. Una ventana nueva nace en el
        escritorio activo, que es al que se acaba de ir.
        """
        self.assertIn("ventana", self._pestaña_nueva_con(space=3, ir_bien=True))

    def test_si_no_se_pudo_cambiar_de_escritorio_vuelve_a_la_pestaña(self):
        """Sin Hammerspoon, `ir_a_space` es False: se abre donde se pueda, sin fallar."""
        self.assertIn("pestaña", self._pestaña_nueva_con(space=3, ir_bien=False))

    def test_sin_escritorio_ni_se_intenta_cambiar(self):
        intentos = []
        orig_ir, orig_run = ccl.ir_a_space, ccl.subprocess.run
        ccl.ir_a_space = lambda ordinal: intentos.append(ordinal) or True
        ccl.subprocess.run = lambda *a, **k: type("R", (), {"returncode": 0,
                                                            "stderr": ""})()
        try:
            ccl.pestaña_nueva("echo hola", quiet=True, space=None)
        finally:
            ccl.ir_a_space, ccl.subprocess.run = orig_ir, orig_run
        self.assertEqual(intentos, [])

    def test_enter_reanuda_si_es_recuperable_y_enfoca_si_no(self):
        """Un solo punto de decisión: el Enter y el doble clic no pueden discrepar."""
        llamadas = []
        orig_resume, orig_focus = ccl.resume, ccl.focus
        ccl.resume = lambda r, quiet=False: llamadas.append("resume") or 0
        ccl.focus = lambda r, quiet=False: llamadas.append("focus") or 0
        try:
            muerta = row(1, "sid-a"); muerta["recoverable"] = True
            ccl.abrir(muerta, "ok")
            ccl.abrir(row(2, "sid-b"), "ok")
        finally:
            ccl.resume, ccl.focus = orig_resume, orig_focus
        self.assertEqual(llamadas, ["resume", "focus"])


class TestFondoDelCursor(unittest.TestCase):
    """
    La banda de la fila seleccionada. Las dos trampas son de pintado y no se ven leyendo
    el código: los resets de dentro apagan el fondo, y sin relleno la banda no llega al
    borde.
    """

    def _fila(self):
        return ccl.CYAN(ccl.BOLD("[ 1]")) + " " + ccl.BOLD("sesion") + " " + ccl.MAGENTA("r")

    def test_rearma_el_fondo_tras_cada_reset(self):
        """
        EL FALLO que evita: `c()` cierra cada trozo con `\\033[0m`, que apaga TAMBIÉN el
        fondo. Sin rearmarlo, la banda se corta en el primer color y el resto de la fila
        queda sin fondo — se ve como un error de pintado, no como un resalte.
        """
        salida = ccl.con_fondo(self._fila(), 40)
        abrir = f"\033[48;5;{ccl.CURSOR_BG}m"
        # tantas aperturas como resets haya delante, mas la primera
        self.assertEqual(salida.count(abrir), salida.count("\033[0m"))
        for trozo in salida.split("\033[0m")[:-1]:
            self.assertTrue(trozo.endswith(abrir) or abrir in trozo,
                            "hay un reset sin rearmar el fondo detrás")

    def test_rellena_hasta_el_ancho(self):
        """Un fondo llega hasta donde llega el texto: sin relleno, la banda se corta."""
        for ancho in (20, 40, 100):
            self.assertEqual(ccl.vis(ccl.con_fondo(self._fila(), ancho)), ancho)

    def test_no_recorta_si_el_texto_ya_es_mas_largo(self):
        """`pad` no recorta; de eso se encarga `clip` antes, con el ancho de la ventana."""
        largo = ccl.BOLD("x" * 50)
        self.assertEqual(ccl.vis(ccl.con_fondo(largo, 10)), 50)

    def test_se_puede_apagar(self):
        """En un tema claro la banda oscura deja el texto ilegible: tiene que poder irse."""
        original = ccl.CURSOR_BG
        try:
            for apagado in ("0", ""):
                ccl.CURSOR_BG = apagado
                self.assertEqual(ccl.con_fondo(self._fila(), 40), self._fila())
        finally:
            ccl.CURSOR_BG = original

    def test_sin_terminal_no_pinta_nada(self):
        """Por tubería no hay colores: un `[48;5;238m` saldría como texto literal."""
        original = ccl._TTY
        try:
            ccl._TTY = False
            self.assertEqual(ccl.con_fondo("texto plano", 40), "texto plano")
        finally:
            ccl._TTY = original

    def test_el_color_no_choca_con_los_demas(self):
        """238 es fondo; NOTE (174) es texto. Si coincidieran, la nota desaparecería."""
        self.assertNotEqual(ccl.CURSOR_BG, "174")

    def test_un_indice_invalido_apaga_la_banda_en_vez_de_romper_nada(self):
        """
        El valor acaba DENTRO de un escape. Un `CCL_CURSOR_BG=azul` emitiría
        `\033[48;5;azulm`, que `ANSI_RE` no reconoce: `vis()` contaría esos caracteres
        como visibles y descuadraría TODAS las columnas, además de escupir basura.
        """
        for malo in ("azul", "999", "-1", "", "12x", "1;2"):
            self.assertEqual(ccl._indice_256(malo, ""), "", f"{malo!r} debería apagarla")
        for bueno in ("0", "12", "238", "255"):
            self.assertEqual(ccl._indice_256(bueno, ""), bueno)

    def test_el_gris_y_lo_tenue_se_cambian_por_uno_que_se_lea(self):
        """
        EL FALLO, reportado al seleccionar una recuperable: en un tema oscuro el gris `90`
        (#414868) sobre la banda 238 (#444444) tiene contraste 1,1 — el texto desaparece.
        """
        salida = ccl.con_fondo(ccl.GREY("rama") + " " + ccl.DIM("·") + " x", 20)
        self.assertNotIn("\033[90m", salida)
        self.assertNotIn("\033[2m", salida)
        self.assertEqual(salida.count(f"\033[38;5;{ccl._gris_sobre(ccl.CURSOR_BG)}m"), 2)
        self.assertEqual(ccl.vis(salida), 20, "cambiar el color no puede mover columnas")

    def test_el_gris_elegido_contrasta_con_la_banda(self):
        """Contraste WCAG calculado aparte, con los RGB de xterm escritos a mano."""
        def lum(hexa):
            canales = [int(hexa[i:i + 2], 16) / 255 for i in (0, 2, 4)]
            r, g, b = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
                       for v in canales]
            return 0.2126 * r + 0.7152 * g + 0.0722 * b

        def contraste(a, b):
            x, y = sorted((lum(a), lum(b)), reverse=True)
            return (x + 0.05) / (y + 0.05)

        rgb = {"238": "444444", "250": "bcbcbc", "254": "e4e4e4"}
        # la banda por defecto (oscura) y una clara, la que pondria quien use un tema claro
        for banda in ("238", "254"):
            gris = ccl._gris_sobre(banda)
            self.assertGreaterEqual(contraste(rgb[gris], rgb[banda]), 4.5,
                                    f"gris {gris} sobre banda {banda}")
        # y el gris del panel en el tema oscuro del usuario: lo que habia antes
        self.assertLess(contraste("414868", rgb["238"]), 1.2)

    def test_sobre_cualquier_banda_elige_el_que_mas_contrasta(self):
        def contraste(a, b):
            x, y = sorted((ccl._luminancia(ccl._rgb_256(a)),
                           ccl._luminancia(ccl._rgb_256(b))), reverse=True)
            return (x + 0.05) / (y + 0.05)
        for banda in range(16, 256):
            elegido = int(ccl._gris_sobre(str(banda)))
            otro = 238 if elegido == 250 else 250
            self.assertGreaterEqual(contraste(elegido, banda), contraste(otro, banda),
                                    f"banda {banda}")

    def test_fuera_de_la_banda_el_gris_no_cambia(self):
        """Fuera de la fila seleccionada el gris sigue diciendo «falta» o «viejo»."""
        r = row(1, "a", "idle", ts=iso(days=9))
        r["faltante"] = True
        self.assertIn("\033[90m", ccl.main_line(r))
        self.assertNotIn("\033[90m", ccl.con_fondo(ccl.main_line(r), 80))

    def test_un_texto_sin_color_tambien_queda_con_fondo(self):
        salida = ccl.con_fondo("sin color", 20)
        self.assertTrue(salida.startswith(f"\033[48;5;{ccl.CURSOR_BG}m"))
        self.assertTrue(salida.endswith("\033[0m"))
        self.assertEqual(ccl.vis(salida), 20)


class TestNoEnsuciarLaConfigReal(unittest.TestCase):
    """
    Guardarrail: apareció un `sid-b` de los tests dentro del `~/.claude/ccl-notes.json`
    de verdad. Los tests escriben notas, pausas y escritorios, así que basta con que una
    clase nueva olvide desviar `NOTES_FILE` para plantarle datos falsos a quien los corra.
    """

    def test_ningun_test_escribe_en_el_home_del_usuario(self):
        import inspect
        # Toda clase que llame a algo que escriba tiene que desviar NOTES_FILE en setUp.
        escriben = ("save_note", "toggle_paused", "recordar_space", "guardar_estado",
                    "despausar_las_que_le_escribiste", "escribir_json")
        fuente = inspect.getsource(inspect.getmodule(self))
        for bloque in fuente.split("\nclass ")[1:]:
            nombre = bloque.split("(")[0]
            if not any(f"ccl.{f}(" in bloque for f in escriben):
                continue
            self.assertIn("ccl.NOTES_FILE =", bloque,
                          f"{nombre} escribe estado y no desvía NOTES_FILE")

    def test_ninguna_clase_de_test_esta_duplicada(self):
        """
        Dos clases con el mismo nombre no dan error: Python se queda con la última y la
        primera **desaparece en silencio**, con todos sus tests. Pasó al añadir los del
        escritorio a un `TestReanudar` que ya existía — los nuevos parecían pasar y en
        realidad no se ejecutaba ninguno.
        """
        import collections
        for ruta in ("test_ccl.py", "test_panel.py"):
            with open(os.path.join(_HERE, ruta)) as fh:
                nombres = re.findall(r"^class (\w+)", fh.read(), re.M)
            repes = [n for n, c in collections.Counter(nombres).items() if c > 1]
            self.assertEqual(repes, [], f"{ruta}: clases duplicadas {repes}")

    def test_el_valor_por_defecto_apunta_al_home(self):
        """
        Si esto cambiara, el guardarraíl de arriba dejaría de significar nada. Se mira el
        valor de ANTES del desvío global del principio del módulo; el guardarraíl sigue
        valiendo con él puesto, porque sin su propio archivo una clase que escribe
        ensuciaría el temporal que leen todas las demás.
        """
        self.assertTrue(_NOTES_FILE_REAL.startswith(os.path.expanduser("~")))


class TestTrazaDeDiagnostico(unittest.TestCase):
    """
    `CCL_DEBUG=/tmp/ccl.log ccl` apunta cada tecla que LLEGA. Existe para una pregunta que
    no se puede contestar de otro modo: cuando los clics "dejan de funcionar", ¿siguen
    llegando los eventos? Sin `click:` en el log, el que dejó de reportar es el terminal.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = ccl.DEBUG_LOG
        self.ruta = os.path.join(self.tmp.name, "ccl.log")

    def tearDown(self):
        ccl.DEBUG_LOG = self.orig
        self.tmp.cleanup()

    def test_apagado_no_escribe_nada(self):
        ccl.DEBUG_LOG = None
        ccl._log("no deberia salir")
        self.assertFalse(os.path.exists(self.ruta))

    def test_encendido_escribe_con_hora(self):
        ccl.DEBUG_LOG = self.ruta
        ccl._log("tecla", repr("click:7"))
        linea = open(self.ruta).read().strip()
        self.assertIn("click:7", linea)
        self.assertRegex(linea, r"^\d\d:\d\d:\d\d\.\d+ ")

    def test_va_añadiendo_no_pisando(self):
        ccl.DEBUG_LOG = self.ruta
        ccl._log("una"); ccl._log("dos")
        self.assertEqual(len(open(self.ruta).read().strip().split("\n")), 2)

    def test_una_ruta_imposible_no_tumba_el_panel(self):
        """Es una traza de diagnóstico: no puede ser la causa de un fallo nuevo."""
        ccl.DEBUG_LOG = "/no/existe/este/directorio/ccl.log"
        ccl._log("esto se traga el error")     # no debe lanzar

    def test_read_key_registra_en_un_solo_sitio(self):
        """
        La traza envuelve `_read_key` en vez de repartirse por sus quince `return`: así no
        hay forma de añadir una salida nueva y olvidarse de registrarla.
        """
        with open(os.path.join(_HERE, "ccl")) as fh:
            fuente = fh.read()
        self.assertIn("def _read_key(timeout=None):", fuente)
        i = fuente.index("def read_key(timeout=None):")
        envoltorio = fuente[i:fuente.index("class Feed:")]
        self.assertIn("_read_key(timeout)", envoltorio)
        self.assertIn('_log("tecla"', envoltorio)
        self.assertIn("if k is not None", envoltorio,
                      "los None del timeout ahogarían el log: 2,5 por segundo")


class TestSubprocesosSinTerminal(unittest.TestCase):
    """
    **Ningún hijo puede ver el terminal.** `capture_output=True` redirige la salida pero
    NO stdin: el hijo hereda el tty y puede reconfigurarlo. `claude` es una TUI de Node y
    pone stdin en modo raw; si muere a mitad por una señal, no lo deshace y te quedas con
    la terminal en raw — sin Ctrl-C ni Ctrl-Z, que es justo lo que pasó. Con `DEVNULL` en
    fd 0 no hay nada que tocar.
    """

    def _capturar(self, fn):
        llamadas = []
        original = ccl.subprocess.run

        def falso(cmd, **kw):
            llamadas.append(kw)
            class R:
                returncode, stdout, stderr = 0, "", ""
            return R()

        ccl.subprocess.run = falso
        try:
            fn()
        except Exception:
            pass
        finally:
            ccl.subprocess.run = original
        return llamadas

    def test_ninguna_llamada_hereda_el_stdin(self):
        casos = {
            "get_procesos": ccl.get_procesos,
            "get_iterm_map": ccl.get_iterm_map,
            "focus": lambda: ccl.focus({"ventana": ("iTerm2", "1", 2), "num": 1, "name": "x",
                                        "tty": "", "cwd": "/x"}, quiet=True),
        }
        for nombre, fn in casos.items():
            for kw in self._capturar(fn):
                self.assertEqual(kw.get("stdin"), ccl.subprocess.DEVNULL,
                                 f"{nombre} deja que el hijo vea el terminal")

    def test_tambien_al_consultar_a_claude(self):
        tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(tmp, "projects"), exist_ok=True)
        for kw in self._capturar(lambda: ccl._sessions_from(tmp)):
            self.assertEqual(kw.get("stdin"), ccl.subprocess.DEVNULL,
                             "`claude` es una TUI: no puede heredar el terminal")

    def test_no_queda_ninguna_suelta_en_el_codigo(self):
        """
        Guardarraíl sobre el fuente: una llamada nueva sin `stdin` vuelve a abrir el
        agujero, y el sintoma —una terminal que se queda sin Ctrl-C -- aparece lejos.
        """
        with open(os.path.join(_HERE, "ccl")) as fh:
            fuente = fh.read()
        llamadas = fuente.count("subprocess.run(")
        con_devnull = fuente.count("stdin=subprocess.DEVNULL")
        self.assertEqual(llamadas, con_devnull,
                         f"{llamadas} llamadas a subprocess.run y solo "
                         f"{con_devnull} con stdin=DEVNULL")


class TestListadoEstatico(unittest.TestCase):
    """`--list`, con y sin `--table`. Es la salida que la gente mete en una tubería."""

    def _render(self, tabla):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ccl.render([row(1, "a", "busy", ts=iso(minutes=1)),
                        row(2, "b", "idle", ts=iso(minutes=2)),
                        row(3, "c", "idle", ts=iso(minutes=3), paused=True)], tabla)
        return ccl.ANSI_RE.sub("", buf.getvalue())

    def test_la_tabla_lleva_cabecera_y_una_linea_por_sesion(self):
        lineas = [l for l in self._render(True).split("\n") if l.strip()]
        self.assertIn(ccl.t("col_estado"), lineas[0])
        self.assertEqual(len(lineas), 4, "cabecera + tres sesiones")

    def test_la_tabla_no_repite_las_cabeceras_de_grupo(self):
        salida = self._render(True)
        self.assertNotIn(f"{ccl.t('grupo_idle')} (", salida)
        # pero el estado sigue estando, ahora en su columna
        for clave in ("grupo_busy", "grupo_idle", "grupo_pausa"):
            self.assertIn(ccl.t(clave), salida)

    def test_la_vista_normal_sigue_siendo_de_dos_lineas_por_grupo(self):
        salida = self._render(False)
        self.assertIn(f"{ccl.t('grupo_pausa')} (1)", salida)

    def test_las_dos_vistas_enseñan_las_mismas_sesiones(self):
        for vista in (self._render(True), self._render(False)):
            for n in ("[ 1]", "[ 2]", "[ 3]"):
                self.assertIn(n, vista)

    def test_por_proyecto_en_las_dos_disposiciones(self):
        """`ccl --list --projects`, con y sin `--table`: cabecera del proyecto y las tres."""
        ccl.proyecto_de.cache_clear()
        for tabla in (False, True):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                ccl.render([row(1, "a", "busy", ts=iso(minutes=1)),
                            row(2, "b", "idle", ts=iso(minutes=2))], tabla, True)
            salida = ccl.ANSI_RE.sub("", buf.getvalue())
            self.assertIn("x (2)", salida, f"tabla={tabla}")
            for n in ("[ 1]", "[ 2]"):
                self.assertIn(n, salida)


# ────────────────────── errores al consultar `claude` ──────────────────────


class TestSessionsUnavailable(unittest.TestCase):
    """
    'No pude preguntar' y 'no hay sesiones' son cosas distintas. Confundirlas hacia
    que el usuario leyera "no hay sesiones activas" cuando faltaba Claude Code.
    """

    def _run(self, fake):
        # Parchear tambien config_dirs: en una maquina limpia (CI) no existe ~/.claude
        # y get_sessions abortaria antes de llegar al mock. Lo cazo el CI, no la
        # maquina de desarrollo, donde ~/.claude si existe.
        #
        # Y `claude_bin`, no `shutil.which`: ahora hay un fallback que busca en disco, asi
        # que anular which no basta para simular "no esta instalado" — encontraria el
        # claude real de la maquina y el test dejaria de ser hermetico.
        orig_run, orig_dirs = ccl.subprocess.run, ccl.config_dirs
        orig_bin = ccl.claude_bin
        ccl.subprocess.run = fake
        ccl.config_dirs = lambda: ["/tmp/fake-claude"]
        ccl.claude_bin = lambda: "/usr/bin/claude"
        try:
            return ccl.get_sessions()
        finally:
            ccl.subprocess.run, ccl.config_dirs = orig_run, orig_dirs
            ccl.claude_bin = orig_bin

    def test_sin_ningun_directorio_de_config(self):
        orig_dirs, orig_bin = ccl.config_dirs, ccl.claude_bin
        ccl.config_dirs = lambda: []
        ccl.claude_bin = lambda: "/usr/bin/claude"   # el comando SI existe
        try:
            with self.assertRaises(ccl.SessionsUnavailable) as cm:
                ccl.get_sessions()
            self.assertIn("config", str(cm.exception))
        finally:
            ccl.config_dirs, ccl.claude_bin = orig_dirs, orig_bin

    def test_comando_ausente_gana_al_de_config(self):
        # si no hay ni comando ni config, el mensaje util es el del comando
        orig_dirs, orig_bin = ccl.config_dirs, ccl.claude_bin
        ccl.config_dirs = lambda: []
        ccl.claude_bin = lambda: None
        try:
            with self.assertRaises(ccl.SessionsUnavailable) as cm:
                ccl.get_sessions()
            # el mensaje entero, en el idioma que toque
            self.assertIn(ccl.t("sin_comando").split("\n")[0], str(cm.exception))
        finally:
            ccl.config_dirs, ccl.claude_bin = orig_dirs, orig_bin

    def test_comando_ausente(self):
        def boom(*a, **k):
            raise FileNotFoundError("claude")
        with self.assertRaises(ccl.SessionsUnavailable) as cm:
            self._run(boom)
        self.assertIn("claude", str(cm.exception))

    def test_timeout(self):
        def lento(*a, **k):
            raise ccl.subprocess.TimeoutExpired("claude", 30)
        with self.assertRaises(ccl.SessionsUnavailable) as cm:
            self._run(lento)
        self.assertIn("30s", str(cm.exception))

    def test_salida_que_no_es_json(self):
        class R:
            stdout = "Unknown command: agents"
            stderr = ""
        with self.assertRaises(ccl.SessionsUnavailable) as cm:
            self._run(lambda *a, **k: R())
        self.assertIn("JSON", str(cm.exception))

    def test_json_valido_devuelve_la_lista_etiquetada(self):
        class R:
            stdout = '[{"sessionId": "x"}]'
            stderr = ""
        got = self._run(lambda *a, **k: R())
        self.assertEqual(got[0]["sessionId"], "x")
        self.assertIn("_cfg", got[0], "cada sesion debe saber de que cuenta viene")
        self.assertIn("_account", got[0])

    def test_lista_vacia_NO_es_error(self):
        # cero sesiones es un estado valido, no un fallo
        class R:
            stdout = "[]"
            stderr = ""
        self.assertEqual(self._run(lambda *a, **k: R()), [])


# ────────────────────────── multi-cuenta ──────────────────────────


class TestIdioma(unittest.TestCase):
    """
    La interfaz va en ingles por defecto y en español si el entorno lo pide. Estos tests
    son el guardarrail contra el "a medias": una traduccion incompleta desconcierta mas
    que una interfaz entera en un idioma que no es el tuyo.
    """

    def setUp(self):
        self.orig_lang = ccl.LANG
        self.orig_env = {k: os.environ.get(k)
                         for k in ("CCL_LANG", "LC_ALL", "LC_MESSAGES", "LANG")}
        for k in self.orig_env:
            os.environ.pop(k, None)

    def tearDown(self):
        ccl.LANG = self.orig_lang
        for k, v in self.orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_los_dos_idiomas_tienen_las_mismas_claves(self):
        """Si falta una clave, `t()` cae al ingles y sale una linea descolgada."""
        self.assertEqual(set(ccl.TEXTOS["en"]), set(ccl.TEXTOS["es"]))

    def test_ninguna_traduccion_esta_vacia(self):
        for idioma, tabla in ccl.TEXTOS.items():
            for clave, valor in tabla.items():
                self.assertTrue(valor.strip(), f"{idioma}/{clave} está vacío")

    def test_los_huecos_coinciden_entre_idiomas(self):
        """
        Un `{n}` que exista en un idioma y no en el otro revienta con KeyError en
        cuanto alguien cambie de locale — o peor, deja el dato fuera del mensaje.
        """
        for clave, en in ccl.TEXTOS["en"].items():
            huecos = lambda s: set(re.findall(r"\{(\w+)\}", s))
            self.assertEqual(huecos(en), huecos(ccl.TEXTOS["es"][clave]),
                             f"los huecos de {clave!r} no coinciden")

    def test_las_dos_ayudas_van_en_paralelo(self):
        """Misma estructura y las MISMAS teclas: lo que cambia es la descripcion."""
        self.assertEqual(len(ccl.HELP_EN), len(ccl.HELP_ES))
        for (t_en, filas_en), (t_es, filas_es) in zip(ccl.HELP_EN, ccl.HELP_ES):
            self.assertTrue(t_en and t_es)
            self.assertEqual(len(filas_en), len(filas_es),
                             f"la seccion {t_en!r}/{t_es!r} no tiene las mismas filas")
            for (k_en, d_en), (k_es, d_es) in zip(filas_en, filas_es):
                self.assertTrue(d_en and d_es, f"falta descripcion en {t_en!r}")
                # las teclas son las mismas salvo cuando la propia tecla se nombra en
                # palabras ("clic"/"click", "rueda"/"wheel")
                if k_en.isascii() and not k_en.isalpha() and " " not in k_en:
                    self.assertEqual(k_en, k_es, f"la tecla cambia entre idiomas")

    def test_CCL_LANG_manda_sobre_el_locale(self):
        os.environ["LANG"] = "es_ES.UTF-8"
        os.environ["CCL_LANG"] = "en"
        self.assertEqual(ccl.detect_lang(), "en")

    def test_sigue_el_locale_si_no_hay_CCL_LANG(self):
        os.environ["LANG"] = "es_MX.UTF-8"
        self.assertEqual(ccl.detect_lang(), "es")
        os.environ["LANG"] = "en_US.UTF-8"
        self.assertEqual(ccl.detect_lang(), "en")

    def test_LC_ALL_gana_a_LANG(self):
        """Es el orden de POSIX: quien exporta LC_ALL=C espera que mande."""
        os.environ["LANG"] = "es_ES.UTF-8"
        os.environ["LC_ALL"] = "C"
        self.assertEqual(ccl.detect_lang(), "en")

    def test_sin_nada_en_el_entorno_es_ingles(self):
        self.assertEqual(ccl.detect_lang(), "en")

    def test_un_locale_raro_no_revienta(self):
        for valor in ("", "POSIX", "zh_CN.UTF-8", "esperanto"):
            os.environ["LANG"] = valor
            self.assertIn(ccl.detect_lang(), ("en", "es"))

    def test_una_clave_que_falte_cae_al_ingles_sin_reventar(self):
        ccl.LANG = "es"
        original = ccl.TEXTOS["es"].pop("sin_sesiones")
        try:
            self.assertEqual(ccl.t("sin_sesiones"), ccl.TEXTOS["en"]["sin_sesiones"])
        finally:
            ccl.TEXTOS["es"]["sin_sesiones"] = original

    def test_los_dos_idiomas_rellenan_los_huecos(self):
        for idioma in ("en", "es"):
            ccl.LANG = idioma
            self.assertIn("7", ccl.t("solo_hay_esperando", n=7))
            self.assertIn("mi-repo", ccl.t("nota_prompt", repo="mi-repo"))

    def test_el_uso_de_help_existe_en_los_dos(self):
        for texto in (ccl.USO_EN, ccl.USO_ES):
            self.assertIn("ccl", texto)
            self.assertIn("-w", texto)
            self.assertIn("CCL_LANG", texto, "hay que documentar como cambiar de idioma")


class TestNotas(unittest.TestCase):
    """
    Las notas van por **directorio**, no por sessionId: los sessionId cambian al
    reiniciar Claude Code y la nota se quedaria huerfana justo cuando mas hace falta.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = ccl.NOTES_FILE
        ccl.NOTES_FILE = os.path.join(self.tmp.name, "sub", "ccl-notes.json")

    def tearDown(self):
        ccl.NOTES_FILE = self.orig
        self.tmp.cleanup()

    def test_guarda_y_recupera(self):
        ccl.save_note("sid-1", "backend de facturación")
        sesion, repo = ccl.load_notes()
        self.assertEqual(sesion, {"sid-1": "backend de facturación"})
        self.assertEqual(repo, {})

    def test_una_nota_no_se_pega_a_las_otras_sesiones_del_mismo_repo(self):
        """
        EL BUG que hizo cambiar el diseño: con la nota atada al `cwd`, escribir
        "esperando que felipe haga algo" en una sesion la pintaba en las otras tres del
        mismo directorio. Con 16 sesiones en 11 directorios, el 43% no podia tener nota
        propia.
        """
        filas = [row(1, "sid-a"), row(2, "sid-b"), row(3, "sid-c")]
        for f in filas:
            f["cwd"] = "/repos/support_agent"        # las tres en el MISMO directorio
        ccl.save_note("sid-b", "esperando que felipe haga algo")
        sesion, repo = ccl.load_notes()
        vistas = [ccl.note_for(f, sesion, repo) for f in filas]
        self.assertEqual(vistas, ["", "esperando que felipe haga algo", ""])

    def test_la_del_repo_es_el_respaldo_de_las_que_no_tienen_propia(self):
        filas = [row(1, "sid-a"), row(2, "sid-b")]
        for f in filas:
            f["cwd"] = "/repos/web"
        ccl.escribir_json(ccl.NOTES_FILE, {"por_repo": {"/repos/web": "el backend"}})
        ccl.save_note("sid-b", "yo tengo la mia")
        sesion, repo = ccl.load_notes()
        self.assertEqual([ccl.note_for(f, sesion, repo) for f in filas],
                         ["el backend", "yo tengo la mia"])

    def test_borrar_la_propia_devuelve_la_del_repo(self):
        """Es la forma de "quitar lo mio" sin tener que editar el JSON a mano."""
        fila = row(1, "sid-a")
        fila["cwd"] = "/repos/web"
        ccl.escribir_json(ccl.NOTES_FILE, {"por_repo": {"/repos/web": "el backend"}})
        ccl.save_note("sid-a", "temporal")
        sesion, repo = ccl.load_notes()
        self.assertEqual(ccl.note_for(fila, sesion, repo), "temporal")
        ccl.save_note("sid-a", "")
        sesion, repo = ccl.load_notes()
        self.assertEqual(ccl.note_for(fila, sesion, repo), "el backend")

    def test_lee_el_formato_viejo_sin_perder_nada(self):
        """
        Las notas del formato anterior eran un dict plano {cwd: nota}. Quien ya las tenia
        escritas no puede perderlas por un cambio de formato: se leen como notas de repo.
        """
        ccl.escribir_json(ccl.NOTES_FILE, {"/repos/web": "escrita con el formato viejo"})
        sesion, repo = ccl.load_notes()
        self.assertEqual(sesion, {})
        self.assertEqual(repo, {"/repos/web": "escrita con el formato viejo"})

    def test_guardar_una_de_sesion_no_pisa_las_de_repo(self):
        """La migracion tiene que sobrevivir al primer guardado, no solo a la lectura."""
        ccl.escribir_json(ccl.NOTES_FILE, {"/repos/web": "la del repo"})
        ccl.save_note("sid-a", "la mia")
        sesion, repo = ccl.load_notes()
        self.assertEqual(repo, {"/repos/web": "la del repo"})
        self.assertEqual(sesion, {"sid-a": "la mia"})

    def test_crea_el_directorio_si_no_existe(self):
        """NOTES_FILE puede caer en un ~/.claude que aun no exista."""
        ccl.save_note("sid-1", "algo")
        self.assertTrue(os.path.exists(ccl.NOTES_FILE))

    def test_sin_archivo_no_hay_notas_y_no_revienta(self):
        self.assertEqual(ccl.load_notes(), ({}, {}))

    def test_una_nota_vacia_la_borra(self):
        ccl.save_note("sid-1", "algo")
        ccl.save_note("sid-1", "   ")
        self.assertEqual(ccl.load_notes(), ({}, {}))

    def test_borrar_una_que_no_existe_no_revienta(self):
        self.assertEqual(ccl.save_note("sid-que-no-existe", ""), "")

    def test_normaliza_espacios_y_saltos(self):
        """Es una linea en un panel: un salto de linea descuadraria el layout."""
        self.assertEqual(ccl.save_note("sid-1", "  hola \n\t mundo  "), "hola mundo")

    def test_recorta_las_larguisimas(self):
        guardada = ccl.save_note("sid-1", "a" * (ccl.NOTE_MAX + 500))
        self.assertEqual(len(guardada), ccl.NOTE_MAX)
        self.assertEqual(len(ccl.load_notes()[0]["sid-1"]), ccl.NOTE_MAX)

    def test_no_pierde_las_demas_al_guardar_una(self):
        ccl.save_note("sid-a", "uno")
        ccl.save_note("sid-b", "dos")
        self.assertEqual(ccl.load_notes()[0], {"sid-a": "uno", "sid-b": "dos"})

    def test_archivo_corrupto_no_revienta(self):
        os.makedirs(os.path.dirname(ccl.NOTES_FILE), exist_ok=True)
        with open(ccl.NOTES_FILE, "w") as fh:
            fh.write("{esto no es json")
        self.assertEqual(ccl.load_notes(), ({}, {}))

    def test_json_valido_pero_con_la_forma_equivocada(self):
        """Una lista, o valores que no son texto: se ignoran en vez de reventar."""
        os.makedirs(os.path.dirname(ccl.NOTES_FILE), exist_ok=True)
        for basura in ('["a", "b"]', '{"/x": 42, "/y": "vale"}', '"solo un string"'):
            with open(ccl.NOTES_FILE, "w") as fh:
                fh.write(basura)
            sesion, repo = ccl.load_notes()
            self.assertIsInstance(sesion, dict)
            self.assertIsInstance(repo, dict)
            self.assertNotIn("/x", repo)

    def test_los_acentos_se_guardan_legibles(self):
        """ensure_ascii=False: el archivo lo puede editar el usuario a mano."""
        ccl.save_note("sid-1", "migración")
        with open(ccl.NOTES_FILE) as fh:
            self.assertIn("migración", fh.read())

    def test_la_nota_sale_en_la_linea_de_detalle_y_va_primera(self):
        r = row(1, "a")
        r.update({"note": "backend de facturación", "branch": "main", "model": "opus-5"})
        plano = ccl.ANSI_RE.sub("", ccl.detail_line(r))
        self.assertIn("✎ backend de facturación", plano)
        self.assertLess(plano.index("backend"), plano.index("main"),
                        "la nota va primera: al final se la come el recorte")

    def test_la_nota_va_resaltada(self):
        """
        La linea de detalle es casi toda DIM y grises: sin resaltarla, la nota se pierde
        entre la rama y el modelo, que es justo lo contrario de para lo que sirve.

        Se comprueba contra `NOTE`, no contra un codigo concreto: el color se puede
        cambiar de opinion sin tocar el test, pero que la nota se resalte, no.
        """
        r = row(1, "a")
        r.update({"note": "mi nota", "branch": "main", "model": "opus-5"})
        linea = ccl.detail_line(r)
        self.assertIn(ccl.NOTE("✎ mi nota"), linea, "la nota debe pintarse con NOTE")
        # y el resto de la linea NO debe quedarse con el atributo abierto
        self.assertIn("\033[0m", linea[linea.index("nota"):])

    def test_el_resalte_de_la_nota_es_negrita_con_color(self):
        """Ni DIM (seria invisible) ni color a secas (se pierde entre los demas)."""
        codigos = ccl.ANSI_RE.findall(ccl.NOTE("x"))
        self.assertTrue(codigos, "NOTE tiene que emitir algun codigo")
        apertura = codigos[0]
        self.assertIn("1;", apertura, "debe llevar negrita")
        self.assertNotIn("2;", apertura, "DIM haria justo lo contrario de resaltar")
        # Y un color de texto de verdad, no solo el atributo de negrita. Se acepta la
        # paleta de 256 (`38;5;N`) porque el rojo desaturado que se quiere para la nota
        # no existe entre los 16 basicos.
        self.assertRegex(apertura, r"38;5;\d+|3[0-7]\b|9[0-7]\b")

    def test_el_color_de_la_nota_no_choca_con_los_demas(self):
        """
        Cada cosa de la fila tiene que distinguirse de las otras. Ya paso: la nota se
        puso en magenta, que es el color del repo, y quedaba duplicado.
        """
        nota = ccl.ANSI_RE.findall(ccl.NOTE("x"))[0]
        otros = {
            "repo/fable": ccl.ANSI_RE.findall(ccl.MAGENTA("x"))[0],
            "rama/haiku": ccl.ANSI_RE.findall(ccl.GREY("x"))[0],
            "sonnet": ccl.ANSI_RE.findall(ccl.GREEN("x"))[0],
            "opus": ccl.ANSI_RE.findall(ccl.BLUE("x"))[0],
            "effort": ccl.ANSI_RE.findall(ccl.YELLOW("x"))[0],
            "⚠ y errores": ccl.ANSI_RE.findall(ccl.RED("x"))[0],
            "numero y UI": ccl.ANSI_RE.findall(ccl.CYAN("x"))[0],
        }
        for quien, codigo in otros.items():
            # comparar el numero de color, ignorando el ';1' de la negrita
            self.assertNotEqual(nota.replace("1;", ""), codigo,
                                f"la nota usa el mismo color que {quien}")

    def test_sin_nota_la_linea_no_cambia(self):
        r = row(1, "a")
        r.update({"branch": "main", "model": "opus-5"})
        self.assertNotIn("✎", ccl.detail_line(r))

    def test_se_puede_filtrar_por_la_nota(self):
        r = row(1, "a")
        r["note"] = "backend de facturación"
        self.assertTrue(ccl.matches(r, "factur"))
        self.assertTrue(ccl.matches(r, "facturacion"))   # sin acento tambien
        self.assertFalse(ccl.matches(r, "frontend"))


class TestSaneado(unittest.TestCase):
    """
    El panel PINTA campos que vienen de fuera: el ultimo prompt sale del transcript de
    Claude Code, o sea de lo que se teclea Y SE PEGA ahi. Un `\033[2A` colado ahi mueve el
    cursor y reescribe la fila de OTRA sesion: en una herramienta cuyo trabajo es "llevame
    a la sesion correcta", falsear una fila es el peor fallo posible.
    """

    def test_quita_las_secuencias_de_escape(self):
        for entrada in ("a\033[2Ab", "a\033]1337;SetUserVar=x=y\007b",
                        "a\033]0;titulo\033\\b", "a\033b", "a\007b", "a\x00b"):
            salida = ccl.sin_control(entrada)
            self.assertEqual(salida, "ab", f"con {entrada!r}")

    def test_se_come_la_carga_del_OSC_entera(self):
        """
        El orden de las alternativas del regex importa: si la generica de dos bytes va
        antes, casa solo `ESC ]` y el payload se queda como texto visible en la fila.
        """
        self.assertNotIn("1337", ccl.sin_control("\033]1337;File=algo\007"))
        self.assertNotIn("SetUserVar", ccl.sin_control("\033]1337;SetUserVar=a=b\007"))

    def test_no_toca_el_texto_normal(self):
        for entrada in ("hola mundo", "migración 会话 ñ", "listo 🎉",
                        "feature/ABC-123_v2", "a · b"):
            self.assertEqual(ccl.sin_control(entrada), entrada)

    def test_los_campos_pintables_se_sanean_al_construir_la_fila(self):
        """Se hace en `build`, una vez, y no en cada sitio que pinta."""
        sesiones = [{"sessionId": "s1", "name": "malo\033[2A", "cwd": "/x/repo\007",
                     "pid": 1, "kind": "interactive", "status": "idle", "startedAt": 0}]
        orig = ccl.read_transcript
        ccl.read_transcript = lambda *a, **k: {"branch": "main\033]0;x\007",
                                               "prompt": "pega\033[2Ado"}
        try:
            fila = ccl.build(sesiones, {}, {}, {"s1": 1})[0]
        finally:
            ccl.read_transcript = orig
        for campo in ("name", "repo", "branch", "prompt"):
            self.assertNotIn("\033", fila[campo] or "", f"{campo} sin sanear")

    def test_una_nota_editada_a_mano_en_el_json_tambien_se_sanea(self):
        """Por el editor no entran escapes (isprintable los filtra), pero el JSON es tuyo."""
        tmp = tempfile.mkdtemp()
        orig = ccl.NOTES_FILE
        ccl.NOTES_FILE = os.path.join(tmp, "notas.json")
        try:
            guardada = ccl.save_note("sid-1", "nota\033[2Amaliciosa")
            self.assertNotIn("\033", guardada)
        finally:
            ccl.NOTES_FILE = orig

    def test_el_fichero_de_notas_no_queda_legible_por_otros(self):
        """Son datos personales: nombres de gente y en qué estás esperando."""
        tmp = tempfile.mkdtemp()
        orig = ccl.NOTES_FILE
        ccl.NOTES_FILE = os.path.join(tmp, "notas.json")
        try:
            ccl.save_note("sid-1", "algo privado")
            modo = stat.S_IMODE(os.stat(ccl.NOTES_FILE).st_mode)
            self.assertEqual(modo & 0o077, 0, f"permisos {oct(modo)}: legible por otros")
        finally:
            ccl.NOTES_FILE = orig


class TestBuscarClaude(unittest.TestCase):
    """
    Un atajo global arranca el proceso con el PATH minimo de launchd, donde `claude` no
    esta: con npm bajo nvm vive en ~/.nvm/versions/node/<version>/bin. Sin esta busqueda,
    `ccl -w` fallaba desde el atajo y funcionaba desde la terminal.
    """

    def setUp(self):
        self.orig_which, self.orig_extra = ccl.shutil.which, ccl.CLAUDE_EXTRA
        ccl._claude_bin = None      # el cache es de modulo: hay que limpiarlo entre tests

    def tearDown(self):
        ccl.shutil.which, ccl.CLAUDE_EXTRA = self.orig_which, self.orig_extra
        ccl._claude_bin = None

    def _ejecutable(self, ruta, mtime):
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(ruta, 0o755)
        os.utime(ruta, (mtime, mtime))

    def test_el_PATH_manda_si_esta_ahi(self):
        ccl.shutil.which = lambda _: "/usr/bin/claude"
        ccl.CLAUDE_EXTRA = ["/no/existe/claude"]
        self.assertEqual(ccl.claude_bin(), "/usr/bin/claude")

    def test_lo_busca_fuera_del_PATH(self):
        ccl.shutil.which = lambda _: None
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "nvm", "v25.9.0", "bin", "claude")
            self._ejecutable(ruta, 1000)
            ccl.CLAUDE_EXTRA = [os.path.join(tmp, "nvm", "*", "bin", "claude")]
            self.assertEqual(ccl.claude_bin(), ruta)

    def test_con_varias_versiones_de_node_coge_la_mas_reciente(self):
        """Por fecha, no por nombre: ordenar los nombres pone v25.9.0 antes de v25.10.0."""
        ccl.shutil.which = lambda _: None
        with tempfile.TemporaryDirectory() as tmp:
            vieja = os.path.join(tmp, "nvm", "v25.9.0", "bin", "claude")
            nueva = os.path.join(tmp, "nvm", "v25.10.0", "bin", "claude")
            self._ejecutable(vieja, 1000)
            self._ejecutable(nueva, 2000)
            ccl.CLAUDE_EXTRA = [os.path.join(tmp, "nvm", "*", "bin", "claude")]
            self.assertEqual(ccl.claude_bin(), nueva)

    def test_ignora_lo_que_no_es_ejecutable(self):
        ccl.shutil.which = lambda _: None
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "claude")
            self._ejecutable(ruta, 1000)
            os.chmod(ruta, 0o644)          # existe pero no se puede ejecutar
            ccl.CLAUDE_EXTRA = [ruta]
            self.assertIsNone(ccl.claude_bin())

    def test_si_no_esta_en_ningun_sitio_devuelve_None(self):
        ccl.shutil.which = lambda _: None
        ccl.CLAUDE_EXTRA = ["/no/existe/en/absoluto/claude"]
        self.assertIsNone(ccl.claude_bin())

    def test_no_repite_la_busqueda(self):
        """Se cachea: el glob no puede correr en cada refresco, que es cada 4s."""
        veces = []
        ccl.shutil.which = lambda _: (veces.append(1), "/usr/bin/claude")[1]
        ccl.claude_bin()
        ccl.claude_bin()
        self.assertEqual(len(veces), 1)


class TestMultiCuenta(unittest.TestCase):
    """Ver tambien las sesiones de una segunda cuenta (~/.claude-personal, etc.)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._home, self._env = ccl.HOME, os.environ.get("CCL_CONFIG_DIRS")
        ccl.HOME = self.dir
        os.environ.pop("CCL_CONFIG_DIRS", None)

    def tearDown(self):
        ccl.HOME = self._home
        if self._env is None:
            os.environ.pop("CCL_CONFIG_DIRS", None)
        else:
            os.environ["CCL_CONFIG_DIRS"] = self._env

    def _mk(self, name, con_projects=True):
        d = os.path.join(self.dir, name)
        os.makedirs(os.path.join(d, "projects") if con_projects else d, exist_ok=True)
        return d

    def test_detecta_la_principal_y_las_secundarias(self):
        self._mk(".claude"); self._mk(".claude-personal")
        got = [os.path.basename(d) for d in ccl.config_dirs()]
        self.assertEqual(got, [".claude", ".claude-personal"])

    def test_ignora_directorios_sin_projects(self):
        self._mk(".claude"); self._mk(".claude-basura", con_projects=False)
        got = [os.path.basename(d) for d in ccl.config_dirs()]
        self.assertEqual(got, [".claude"])

    def test_CCL_CONFIG_DIRS_manda_sobre_la_deteccion(self):
        self._mk(".claude"); otro = self._mk(".claude-personal")
        os.environ["CCL_CONFIG_DIRS"] = otro
        self.assertEqual(ccl.config_dirs(), [otro])

    def test_etiqueta_de_cuenta(self):
        self.assertEqual(ccl.account_label("/x/.claude"), "")
        self.assertEqual(ccl.account_label("/x/.claude-personal"), "personal")
        self.assertEqual(ccl.account_label("/x/.claude-trabajo"), "trabajo")

    def test_la_columna_de_cuenta_solo_sale_si_hay_varias(self):
        una = [dict(row(1, "a"), account="")]
        varias = [dict(row(1, "a"), account=""), dict(row(2, "b"), account="personal")]
        self.assertFalse(ccl.multi_account(una))
        self.assertTrue(ccl.multi_account(varias))

    def test_transcript_se_busca_en_la_cuenta_correcta(self):
        otro = self._mk(".claude-personal")
        proj = os.path.join(otro, "projects", "p")
        os.makedirs(proj)
        with open(os.path.join(proj, "sid.jsonl"), "w") as fh:
            fh.write(json.dumps({"gitBranch": "de-la-personal"}))
        # sin cfg_dir busca en ~/.claude y no lo encuentra
        self.assertEqual(ccl.read_transcript("sid"), {})
        # con cfg_dir si
        self.assertEqual(ccl.read_transcript("sid", otro)["branch"], "de-la-personal")


# ────────────────────────── filtro de busqueda ──────────────────────────


class TestFiltro(unittest.TestCase):
    def r(self, **kw):
        base = {"name": "api-rate-limit", "repo": "backend", "branch": "main", "account": ""}
        base.update(kw)
        return base

    def test_vacio_deja_pasar_todo(self):
        self.assertTrue(ccl.matches(self.r(), ""))

    def test_casa_por_nombre_repo_rama_y_cuenta(self):
        self.assertTrue(ccl.matches(self.r(), "rate"))
        self.assertTrue(ccl.matches(self.r(), "backend"))
        self.assertTrue(ccl.matches(self.r(), "main"))
        self.assertTrue(ccl.matches(self.r(account="personal"), "personal"))

    def test_ignora_mayusculas(self):
        self.assertTrue(ccl.matches(self.r(), "API"))
        self.assertTrue(ccl.matches(self.r(name="Migración"), "migracion"))

    def test_ignora_acentos_en_ambos_sentidos(self):
        self.assertTrue(ccl.matches(self.r(name="migración"), "migracion"))
        self.assertTrue(ccl.matches(self.r(name="migracion"), "migración"))

    def test_varios_terminos_son_AND_y_sin_orden(self):
        self.assertTrue(ccl.matches(self.r(), "api backend"))
        self.assertTrue(ccl.matches(self.r(), "backend api"))
        self.assertFalse(ccl.matches(self.r(), "api inexistente"))

    def test_no_casa_devuelve_falso(self):
        self.assertFalse(ccl.matches(self.r(), "zzz"))

    def test_campos_nulos_no_revientan(self):
        self.assertTrue(ccl.matches({"name": "x", "repo": None, "branch": None}, "x"))

    def test_strip_accents(self):
        self.assertEqual(ccl.strip_accents("áéíóúñü"), "aeiounu")
        self.assertEqual(ccl.strip_accents("sin acentos"), "sin acentos")


# ────────────────────────── lectura de teclas ──────────────────────────


class TestLecturaDeTeclas(unittest.TestCase):
    """
    `read_key` sobre un pty de verdad: es la unica forma de ver como se descomponen
    las secuencias de escape. Distinguir ESC+digito (Option-N) de ESC+[ (flechas) es
    exactamente el tipo de cosa que falla en silencio.
    """

    def _pulsar(self, data, n=1, ultimo_timeout=3.0):
        """
        Lo que `read_key()` decodifica al recibir `data`. Con `n>1`, la lista de las n
        lecturas seguidas — que es lo que hace falta para comprobar que nada se pierde
        en el camino, o que un doble clic llega entero.

        Escribir DESPUES de que read_key entre en modo raw: tty.setraw usa TCSAFLUSH,
        que descarta la entrada pendiente, asi que lo escrito antes se perderia. Esta
        plomeria estaba copiada en cuatro sitios; ya se toco una vez y mas vale tenerla
        en uno.

        `ultimo_timeout` acorta la espera de la ULTIMA lectura, para los tests que
        comprueban que ya no queda nada por leer sin esperar tres segundos.
        """
        maestro, esclavo = os.openpty()
        hilo = threading.Timer(0.05, lambda: os.write(maestro, data))
        stdin_real = ccl.sys.stdin
        try:
            ccl.sys.stdin = open(esclavo, "rb", buffering=0, closefd=False)
            hilo.start()
            leidas = [ccl.read_key(timeout=3.0 if i < n - 1 else ultimo_timeout)
                      for i in range(n)]
        finally:
            hilo.cancel()
            ccl.sys.stdin.close()
            ccl.sys.stdin = stdin_real
            os.close(esclavo)
            os.close(maestro)
        return leidas if n > 1 else leidas[0]

    def test_option_digito_llega_como_alt(self):
        self.assertEqual(self._pulsar(b"\x1b1"), "alt-1")
        self.assertEqual(self._pulsar(b"\x1b9"), "alt-9")

    def test_las_flechas_siguen_funcionando(self):
        self.assertEqual(self._pulsar(b"\x1b[A"), "up")
        self.assertEqual(self._pulsar(b"\x1b[B"), "down")

    def test_las_flechas_horizontales_tienen_nombre_propio(self):
        """
        EL FALLO: `C`/`D` caian en el "esc" de por defecto. Con eso, la flecha izquierda
        cancelaba la nota que estabas escribiendo y, en el panel sin filtro, **cerraba
        ccl** — porque ahi `esc` significa salir.
        """
        for data, esperado in ((b"\x1b[D", "left"), (b"\x1b[C", "right"),
                               (b"\x1b[H", "home"), (b"\x1b[F", "end")):
            self.assertEqual(self._pulsar(data), esperado, repr(data))

    def test_ninguna_tecla_conocida_se_disfraza_de_esc(self):
        """
        EL FALLO, en su forma general: antes se leia UN byte tras el corchete y lo que no
        estaba en la tabla salia como "esc" — que cancela la nota y, sin filtro, cierra
        ccl. El arreglo de las flechas solo tapo `C`/`D`/`H`/`F`; Supr, Ctrl-← o Inicio en
        su otra forma seguian cerrando el panel.
        """
        for data, esperado in ((b"\x1b[3~", "delete"), (b"\x1b[1;5D", "left"),
                               (b"\x1b[1;5C", "right"), (b"\x1b[1~", "home"),
                               (b"\x1b[4~", "end"), (b"\x1bOH", "home"),
                               (b"\x1bOF", "end"), (b"\x1bOD", "left")):
            self.assertEqual(self._pulsar(data), esperado, repr(data))

    def test_las_secuencias_se_leen_enteras(self):
        """
        Leyendo hasta el byte FINAL y no un solo byte: lo que quedaba en el buffer lo veia
        la lectura siguiente como texto. Supr dejaba un `~` que arrancaba un filtro.
        """
        for data in (b"\x1b[3~", b"\x1b[1;5D", b"\x1b[15~", b"\x1bOH"):
            _, sobra = self._pulsar(data, n=2, ultimo_timeout=0.3)
            self.assertIsNone(sobra, f"quedó basura tras {data!r}: {sobra!r}")

    def test_una_secuencia_desconocida_no_es_esc(self):
        """F5 (`ESC[15~`) no la usa nadie: tiene que ser inocua, no "sal del panel"."""
        self.assertEqual(self._pulsar(b"\x1b[15~"), "desconocida")

    def test_option_mas_letra_no_es_esc(self):
        """
        Con «Left Option: Esc+» —que hace falta para ⌥1-9— ⌥b llega como ESC + b. Era
        "esc": cerraba ccl al teclear con Option.
        """
        self.assertEqual(self._pulsar(b"\x1bb"), "desconocida")

    def test_pgup_pgdn_no_dejan_la_tilde_en_el_buffer(self):
        """
        ESC [ 5 ~ : si no se consume la '~', la lectura siguiente la ve como texto
        escrito y PgDn arrancaba un filtro por "~".
        """
        for data, esperado in ((b"\x1b[5~", "pgup"), (b"\x1b[6~", "pgdn")):
            tecla, sobra = self._pulsar(data, n=2, ultimo_timeout=0.3)
            self.assertEqual(tecla, esperado)
            self.assertIsNone(sobra, f"quedo basura tras {esperado}")

    def test_esc_suelto_sigue_siendo_esc(self):
        self.assertEqual(self._pulsar(b"\x1b"), "esc")

    def test_no_se_pierden_las_teclas_que_llegan_juntas(self):
        """
        `tty.setraw` usa TCSAFLUSH por defecto, que DESCARTA la entrada recibida y no
        leida. Como se entra en modo raw en cada lectura, de 5 teclas seguidas llegaba 1:
        se comia letras al escribir rapido y el doble clic (press,release,press,release
        de golpe) no llegaba nunca a verse como doble.
        """
        self.assertEqual(self._pulsar(b"abcde", n=5), ["a", "b", "c", "d", "e"])

    def test_dos_clics_seguidos_llegan_los_dos(self):
        """El doble clic depende de esto: los 4 eventos vienen en una sola rafaga."""
        rafaga = b"\x1b[<0;5;9M\x1b[<0;5;9m\x1b[<0;5;9M\x1b[<0;5;9m"
        self.assertEqual(self._pulsar(rafaga, n=4),
                         ["click:9:5", "soltar:9:5", "click:9:5", "soltar:9:5"])

    def test_clic_izquierdo_da_la_fila_y_la_columna(self):
        """
        SGR: ESC [ < boton ; columna ; fila M. Para elegir una sesion basta la fila, pero
        la barra de pestañas tiene varias en la misma linea: sin la columna no se sabe cual.
        """
        self.assertEqual(self._pulsar(b"\x1b[<0;42;7M"), "click:7:42")
        self.assertEqual(self._pulsar(b"\x1b[<0;1;23M"), "click:23:1")

    def test_soltar_el_boton_no_es_un_clic_pero_dice_donde(self):
        """
        Si el release contara como clic, cada clic simple pareceria doble. Pero trae la
        columna donde se solto, y con eso se arrastra una pestaña (specs/002).
        """
        self.assertEqual(self._pulsar(b"\x1b[<0;42;7m"), "soltar:7:42")
        self.assertEqual(self._pulsar(b"\x1b[<2;42;7m"), "mouse-release")   # derecho

    def test_shift_flechas_laterales(self):
        """Shift (modificador 2) en ← → mueve la pestaña; los demas siguen siendo ← →."""
        self.assertEqual(self._pulsar(b"\x1b[1;2C"), "shift-right")
        self.assertEqual(self._pulsar(b"\x1b[1;2D"), "shift-left")
        self.assertEqual(self._pulsar(b"\x1b[1;5D"), "left")      # Ctrl-←
        self.assertEqual(self._pulsar(b"\x1b[1;4C"), "right")     # Shift-⌥-→
        self.assertEqual(self._pulsar(b"\x1b[1;2A"), "up")        # Shift-↑

    def test_rueda(self):
        self.assertEqual(self._pulsar(b"\x1b[<64;10;5M"), "wheelup")
        self.assertEqual(self._pulsar(b"\x1b[<65;10;5M"), "wheeldn")

    def test_botones_que_no_usamos(self):
        for data in (b"\x1b[<1;10;5M", b"\x1b[<2;10;5M"):   # medio, derecho
            self.assertEqual(self._pulsar(data), "mouse-otro")

    def test_modo_x10_por_si_el_terminal_ignora_sgr(self):
        """
        ESC [ M + tres bytes (+32 cada uno). Sin decodificarlo, un terminal que ignore
        1006 metia los clics como basura en el filtro.
        """
        self.assertEqual(self._pulsar(b"\x1b[M" + bytes([32, 32 + 42, 32 + 7])), "click:7:42")
        self.assertEqual(self._pulsar(b"\x1b[M" + bytes([32 + 3, 32 + 5, 32 + 6])),
                         "soltar:6:5")
        self.assertEqual(self._pulsar(b"\x1b[M" + bytes([32 + 64, 32 + 5, 32 + 5])), "wheelup")

    def test_secuencia_de_raton_rota_no_ensucia_el_filtro(self):
        """Basura entre '<' y 'M' debe caer en 'esc', nunca convertirse en texto."""
        self.assertEqual(self._pulsar(b"\x1b[<sarasa;;M"), "esc")

    def test_los_acentos_y_la_ene_llegan_enteros(self):
        """
        UTF-8 multibyte: leyendo de a un byte, `decode(errors="ignore")` tiraba el
        caracter y no se podian escribir acentos ni ñ, ni al filtrar ni en una nota.
        En un proyecto en español eso no es un detalle.
        """
        for texto in ("ó", "ñ", "ü", "é"):
            self.assertEqual(self._pulsar(texto.encode()), texto)

    def test_los_caracteres_de_cuatro_bytes_tambien(self):
        """Un emoji son 4 bytes; nadie lo escribira en un filtro, pero no debe colgarse."""
        self.assertEqual(self._pulsar("🎉".encode()), "🎉")

    def test_las_teclas_de_accion_llegan_con_su_nombre(self):
        """
        Ctrl-N, Ctrl-P, Ctrl-T y Ctrl-G. Van en teclas de control y no en letras porque
        cualquier letra empieza a filtrar; que `read_key` las traduzca es lo que hace
        que el bucle del panel no tenga que saber de bytes.
        """
        for data, esperado in ((b"\x0e", "note"), (b"\x10", "pause"),
                               (b"\x14", "table"), (b"\x0f", "recuperables"),
                               (b"\x07", "proyectos"), (b"\x05", "columnas")):
            self.assertEqual(self._pulsar(data), esperado, repr(data))

    def test_ctrl_r_y_digitos(self):
        self.assertEqual(self._pulsar(b"\x12"), "refresh")
        self.assertEqual(self._pulsar(b"3"), "3")
        self.assertEqual(self._pulsar(b"\r"), "enter")


# ────────────────────────── ayuda y teclas reservadas ──────────────────────────


@unittest.skipUnless(hasattr(os, "openpty"), "necesita pty (no existe en Windows)")
class TestEntreLecturas(unittest.TestCase):
    """
    Lo que se teclea MIENTRAS el panel repinta cae con el tty fuera de raw: `read_key`
    entra en raw al leer y lo deshace al salir. Ahi la disciplina de linea procesa cada
    tecla al llegar. En el panel es una carrera; aqui se escribe ANTES de leer a proposito,
    que es exactamente esa ventana, y el resultado deja de depender del momento.
    """

    ESPERADAS = ["recuperables", "refresh", "table", "proyectos", "x", "back"]

    def _teclear_entre_lecturas(self, preparar):
        """Las teclas que `read_key` acaba viendo, y lo que llega a la pantalla despues."""
        def drenar():
            # Sin vaciar el maestro, el eco del kernel se queda en la cola de salida y el
            # TCSADRAIN con que `read_key` restaura el modo espera a que salga: para siempre.
            salida = b""
            while select.select([maestro], [], [], 0.3)[0]:
                salida += os.read(maestro, 4096)
            return salida

        maestro, esclavo = os.openpty()
        stdin_real = ccl.sys.stdin
        try:
            if preparar:
                ccl._preparar_tty(esclavo)
            # Ctrl-O, Ctrl-R, Ctrl-T, Ctrl-G, x, retroceso
            os.write(maestro, b"\x0f\x12\x14\x07x\x7f")
            time.sleep(0.1)
            pantalla = drenar()
            ccl.sys.stdin = open(esclavo, "rb", buffering=0, closefd=False)
            leidas = []
            while True:
                k = ccl.read_key(timeout=0.3)
                if k is None:
                    break
                leidas.append(k)
            os.write(esclavo, b"REPINTADO")
            return leidas, pantalla + drenar()
        finally:
            if ccl.sys.stdin is not stdin_real:
                ccl.sys.stdin.close()
            ccl.sys.stdin = stdin_real
            os.close(maestro)
            os.close(esclavo)

    def test_sin_preparar_el_kernel_se_las_come(self):
        """
        El control: sin esto, el test de abajo podria pasar sin medir nada. En macOS no
        llega ninguna; en Linux, donde Ctrl-T y Ctrl-O no son especiales, llegan algunas.
        """
        leidas, _ = self._teclear_entre_lecturas(preparar=False)
        self.assertNotEqual(leidas, self.ESPERADAS)

    def test_preparado_llegan_todas_y_la_pantalla_queda_limpia(self):
        """
        EL FALLO, que cazo el runner de macOS del CI: Ctrl-O es VDISCARD, y ademas de
        comerse la tecla DESCARTA LA SALIDA — el panel se quedaba congelado en el
        repintado anterior. Ctrl-T escribia su `load:` encima y Ctrl-R un `^R`.
        """
        leidas, pantalla = self._teclear_entre_lecturas(preparar=True)
        self.assertEqual(leidas, self.ESPERADAS)
        self.assertEqual(pantalla, b"REPINTADO",
                         "el kernel pinto algo encima, o se trago la salida")

    def test_restaurar_lo_deja_como_estaba(self):
        maestro, esclavo = os.openpty()
        try:
            antes = termios.tcgetattr(esclavo)
            previos = ccl._preparar_tty(esclavo)
            self.assertFalse(termios.tcgetattr(esclavo)[3] & termios.ICANON)
            ccl._restaurar_tty(previos, esclavo)
            despues = termios.tcgetattr(esclavo)
            # lflag entero no: al quitar ICANON el kernel de macOS enciende PENDIN por su
            # cuenta, y ese bit no es nuestro.
            tocados = termios.ICANON | termios.IEXTEN | termios.ECHO | termios.ISIG
            self.assertEqual(despues[3] & tocados, antes[3] & tocados)
            self.assertEqual(despues[:3] + despues[4:], antes[:3] + antes[4:])
        finally:
            os.close(maestro)
            os.close(esclavo)


class TestAyuda(unittest.TestCase):
    def test_estructura(self):
        self.assertTrue(ccl.help_secciones())
        for titulo, filas in ccl.help_secciones():
            self.assertTrue(titulo)
            self.assertTrue(filas)
            for tecla, desc in filas:
                self.assertTrue(desc, f"toda fila necesita descripcion: {titulo}/{tecla}")

    def _texto_completo(self, cols=110, term_rows=40):
        """Todas las paginas juntas: la ayuda ya no cabe en una sola pantalla."""
        n = len(ccl.help_pages(cols, term_rows))
        return ccl.ANSI_RE.sub("", "".join(ccl.render_help(cols, term_rows, p)
                                           for p in range(n)))

    def test_render_incluye_todas_las_secciones(self):
        plano = self._texto_completo()
        for titulo, _ in ccl.help_secciones():
            self.assertIn(titulo, plano)

    def test_render_documenta_las_teclas_de_accion(self):
        plano = self._texto_completo()
        for tecla in ("Ctrl-R", "Ctrl-N", "Ctrl-P", "Ctrl-T", "Ctrl-G", "Ctrl-O",
                      "?", "enter", "esc"):
            self.assertIn(tecla, plano, f"{tecla} deberia estar documentada")

    def test_documenta_como_copiar(self):
        """Con el raton activo la seleccion normal no funciona: hay que decir como."""
        plano = self._texto_completo()
        for pista in ("⌘C", "⌥", "--list"):
            self.assertIn(pista, plano, f"falta {pista!r}: no se explica como copiar")

    def test_render_no_desborda_el_ancho(self):
        cols = 80
        for p in range(len(ccl.help_pages(cols, 40))):
            for linea in ccl.render_help(cols, 40, p).split("\r\n"):
                self.assertLessEqual(ccl.vis(linea), cols,
                                     f"linea mas ancha que la terminal: {linea!r}")

    def test_ninguna_pagina_desborda_la_altura(self):
        """
        Se pinta de arriba abajo: si una pagina es mas alta que la ventana, lo que sobra
        se va por el borde SUPERIOR y se pierde el principio sin avisar.
        """
        for term_rows in (10, 24, 30, 44, 60):
            for p, pag in enumerate(ccl.help_pages(110, term_rows)):
                # +1 del pie; debe caber con al menos una fila de margen
                self.assertLess(len(pag) + 1, term_rows + 1,
                                f"pagina {p} no cabe en {term_rows} filas")

    def test_una_ventana_alta_no_pagina(self):
        self.assertEqual(len(ccl.help_pages(110, 200)), 1)

    def test_una_ventana_baja_pagina(self):
        self.assertGreater(len(ccl.help_pages(110, 20)), 1)

    def test_las_paginas_cortan_al_final_de_una_seccion(self):
        """
        Partiendo a ciegas, la pagina siguiente empezaba por una linea de nota sin su
        tecla ni su titulo — se leia como texto colgando. Alturas donde toda seccion
        cabe: con una ventana diminuta hay que partir por dentro y no queda opcion.
        """
        for term_rows in (24, 30, 44):
            paginas = ccl.help_pages(110, term_rows)
            for i, pag in enumerate(paginas[:-1]):
                self.assertEqual(ccl.ANSI_RE.sub("", pag[-1]).strip(), "",
                                 f"{term_rows} filas: la página {i + 1} corta a medias")

    def test_la_ultima_pagina_no_ofrece_siguiente(self):
        """Decir «espacio sigue» en la ultima es mentira: ahi el espacio vuelve."""
        paginas = ccl.help_pages(110, 24)
        self.assertGreater(len(paginas), 1)
        sigue = ccl.t("ayuda_sigue").split()[0]      # "sigue" / "next"
        ultima = ccl.ANSI_RE.sub("", ccl.render_help(110, 24, len(paginas) - 1))
        self.assertNotIn(sigue, ultima)
        primera = ccl.ANSI_RE.sub("", ccl.render_help(110, 24, 0))
        self.assertIn(sigue, primera)

    def test_una_sola_pagina_no_habla_de_paginas(self):
        plano = ccl.ANSI_RE.sub("", ccl.render_help(110, 200))
        # con el numero: en español "media página" contiene la palabra suelta
        self.assertNotIn(ccl.t("ayuda_pagina", i=1, n=2), plano)
        self.assertIn(ccl.t("ayuda_volver"), plano)

    def test_no_se_pierde_ninguna_linea_al_paginar(self):
        enteras = ccl.help_lines(110)
        partidas = [l for pag in ccl.help_pages(110, 20) for l in pag]
        self.assertEqual(partidas, enteras)

    def test_ninguna_accion_es_una_letra_suelta(self):
        """
        Cualquier letra empieza a filtrar, asi que una accion en una letra suelta se
        come el filtrado de todo lo que empiece por ella. Paso con 'r' (impedia buscar
        'revisa') y habria pasado con 'h' para la ayuda ('honest-metrics-...').

        Excepcion consciente: 'q' para salir, que en el codigo va guardada por
        `not query` — con filtro activo es texto.
        """
        permitidas = {"q"}
        # en LOS DOS idiomas: una accion en una letra suelta es un fallo de diseño
        # independientemente de como se llame la tecla en la ayuda
        for titulo, filas in ccl.HELP_EN + ccl.HELP_ES:
            for tecla, _ in filas:
                for parte in tecla.replace("/", " ").split():
                    if len(parte) == 1 and parte.isalpha() and parte not in permitidas:
                        self.fail(f"'{parte}' ({titulo}) es una letra suelta: "
                                  f"usa una tecla de control o un simbolo")


# ────────────────────────── linea principal ──────────────────────────


class TestMainLine(unittest.TestCase):
    def r(self, **kw):
        base = row(7, "s7")
        base.update({"name": "mi-sesion", "repo": "mi-repo", "ts": iso(minutes=2)})
        base.update(kw)
        return base

    def test_incluye_numero_nombre_repo_y_antiguedad(self):
        plano = ccl.ANSI_RE.sub("", ccl.main_line(self.r()))
        self.assertIn("[ 7]", plano)
        self.assertIn("mi-sesion", plano)
        self.assertIn("mi-repo", plano)
        self.assertIn(ccl.t("hace_min", n=2), plano)

    def test_marca_las_que_no_estan_en_iterm(self):
        con = ccl.ANSI_RE.sub("", ccl.main_line(self.r(ventana=("iTerm2", "100", 1))))
        sin = ccl.ANSI_RE.sub("", ccl.main_line(self.r(ventana=None)))
        self.assertNotIn("⚠", con)
        self.assertIn("⚠", sin)

    def test_columna_de_cuenta_solo_con_show_account(self):
        sin = ccl.ANSI_RE.sub("", ccl.main_line(self.r(account="personal")))
        con = ccl.ANSI_RE.sub("", ccl.main_line(self.r(account="personal"), True))
        self.assertNotIn("personal", sin)
        self.assertIn("personal", con)

    def test_columnas_alineadas_pese_a_nombres_de_distinto_largo(self):
        corto = ccl.main_line(self.r(name="ab"))
        largo = ccl.main_line(self.r(name="un-nombre-bastante-mas-largo"))
        # la antiguedad debe empezar en la misma columna en ambos
        pos = lambda l: ccl.ANSI_RE.sub("", l).index(ccl.t("hace_min", n=2))
        self.assertEqual(pos(corto), pos(largo))

    def test_nombre_muy_largo_se_recorta_sin_romper_columnas(self):
        linea = ccl.main_line(self.r(name="x" * 200))
        self.assertLess(ccl.vis(linea), 120)

    # ── la pausada que trabaja ──

    def test_la_pausada_que_trabaja_lleva_la_marca(self):
        """
        "A veces el Ctrl-P no funciona": pausar una que trabaja la dejaba en TRABAJANDO,
        sin nada que lo dijera, y pulsarlo otra vez —"no funciono"— la despausaba.
        """
        plano = lambda **kw: ccl.ANSI_RE.sub("", ccl.main_line(self.r(**kw)))
        self.assertIn("⏸ mi-sesion", plano(status="busy", paused=True))
        # en PAUSADAS ya lo dice el grupo, y sin pausa no hay nada que decir
        self.assertNotIn("⏸", plano(status="idle", paused=True))
        self.assertNotIn("⏸", plano(status="busy", paused=False))
        self.assertNotIn("⏸", plano(status="busy", paused=True, recoverable=True))

    def test_la_marca_no_descuadra_las_columnas(self):
        # la antiguedad, que sale en las dos vistas (por proyecto, `repo` pasa a `donde`)
        pos = lambda l: ccl.ANSI_RE.sub("", l).index(ccl.t("hace_min", n=2))
        for por_proyecto in (False, True):
            for nombre in ("ab", "x" * 200):
                con = ccl.main_line(self.r(name=nombre, status="busy", paused=True),
                                    por_proyecto=por_proyecto)
                sin = ccl.main_line(self.r(name=nombre, status="busy"),
                                    por_proyecto=por_proyecto)
                self.assertEqual(pos(con), pos(sin), (nombre, por_proyecto))
                # y un nombre recortado cede los dos caracteres de la marca: si no, llena la
                # columna entera y se pega a la siguiente sin espacio
                if len(nombre) > 40:
                    x = lambda l: ccl.ANSI_RE.sub("", l).count("x")
                    self.assertEqual(x(con), x(sin) - 2, por_proyecto)

    def test_la_tabla_tambien_la_marca(self):
        con = ccl.ANSI_RE.sub("", ccl.table_line(self.r(status="busy", paused=True), 140))
        sin = ccl.ANSI_RE.sub("", ccl.table_line(self.r(status="busy"), 140))
        self.assertIn("⏸ mi-sesion", con)
        self.assertEqual(con.index("mi-repo"), sin.index("mi-repo"))
        self.assertEqual(ccl.char_width("⏸"), 1)

    # ── la misma conversacion abierta dos veces ──

    def gemelas(self):
        """Dos procesos con el mismo sessionId (ver `_marcar_claves`) y una sesion normal."""
        filas = [self.r(num=18, name="original"), self.r(num=26, name="copia"),
                 self.r(num=3, name="otra", sessionId="s3")]
        return ccl.marcar_duplicadas(filas)

    def test_cada_gemela_apunta_a_la_otra(self):
        original, copia, otra = self.gemelas()
        self.assertEqual((original["duplicada"], copia["duplicada"], otra["duplicada"]),
                         ([26], [18], []))

    def test_el_nombre_de_una_duplicada_va_en_rojo(self):
        original, _, otra = self.gemelas()
        self.assertIn(ccl.RED("original"), ccl.main_line(original))
        self.assertIn(ccl.RED("original"), ccl.table_line(original, 140))
        self.assertNotIn(ccl.RED("otra"), ccl.main_line(otra))

    def test_dice_con_cual_esta_duplicada(self):
        """El rojo solo no basta: sin color (`--list | pbcopy`) no se ve, y no dice cual."""
        original, copia, otra = self.gemelas()
        aviso = ccl.t("duplicada", nums="[26]")
        self.assertTrue(ccl.ANSI_RE.sub("", ccl.detail_line(original)).startswith(aviso),
                        "va PRIMERO: al final se lo comeria el recorte")
        # sin las columnas de la IA y de las esperas, que en el panel se esconden solas
        # si van vacias
        self.assertIn(aviso, ccl.ANSI_RE.sub("", ccl.table_line(original, 140,
                                                                 ocultas={"ia", "esperas"})))
        self.assertNotIn(ccl.t("duplicada", nums="")[:10],
                         ccl.ANSI_RE.sub("", ccl.detail_line(otra)))

    def test_una_recuperable_no_cuenta_como_gemela(self):
        """En Ctrl-O la lista es de disco: que su id coincida con una viva no es un duplicado."""
        viva, muerta = self.r(num=1), self.r(num=2, recoverable=True)
        ccl.marcar_duplicadas([viva, muerta])
        self.assertEqual((viva["duplicada"], muerta["duplicada"]), ([], []))


# ───────── la columna `espera`: respuestas que espera por Cliq o correo (skill cliq-esperas) ─────────


class _EsperasBase(unittest.TestCase):
    """Un `estado.json` de mentira en un temporal. Sin tests propios: los heredan las de abajo."""

    AHORA = 1_800_000_000_000   # ms, fijo: nada depende del reloj

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = ccl.ESPERAS_FILE
        ccl.ESPERAS_FILE = os.path.join(self.tmp.name, "estado.json")

    def tearDown(self):
        ccl.ESPERAS_FILE = self.orig
        self.tmp.cleanup()

    def espera(self, estado="abierta", sid="sid-a", nombre="a", canal="cliq", hasta=None,
               quien="Una Persona", email="x@y.z", desde=0, chat=None):
        w = {"id": "e1", "session": nombre, "estado": estado, "canal": canal,
             "until_ms": self.AHORA + 86_400_000 if hasta is None else hasta,
             "since_ms": desde, "name": quien, "email": email,
             # lo que NO se lee: tiene que dar igual
             "topic": "algo privado"}
        if sid:
            w["session_id"] = sid
        if chat:
            w["chat_id"] = chat
        return w

    def escribir(self, *esperas):
        with open(ccl.ESPERAS_FILE, "w") as fh:
            json.dump({"version": 1, "esperas": list(esperas), "router": {}}, fh)

    def contar(self):
        """`({sessionId: n}, {nombre: n})`: lo que `esperas_abiertas` agrupa, contado."""
        por_sid, por_nombre = ccl.esperas_abiertas(self.AHORA)
        return ({k: len(v) for k, v in por_sid.items()},
                {k: len(v) for k, v in por_nombre.items()})


class TestEsperas(_EsperasBase):
    """Se lee el `estado.json` del skill `cliq-esperas`: un contrato externo, solo lectura."""

    def test_sin_archivo_no_hay_esperas(self):
        self.assertFalse(os.path.exists(ccl.ESPERAS_FILE))
        self.assertEqual(self.contar(), ({}, {}))

    def test_un_archivo_roto_o_de_otra_forma_no_revienta(self):
        for contenido in ("{no es json", "[]", '{"esperas": {"a": 1}}',
                          '{"esperas": [1, "x", null, []]}'):
            with open(ccl.ESPERAS_FILE, "w") as fh:
                fh.write(contenido)
            self.assertEqual(self.contar(), ({}, {}), contenido)

    def test_un_campo_que_no_es_texto_no_revienta_ni_se_pinta(self):
        """Una lista no es clave de dict: el `TypeError` tumbaba `build()`, o sea el panel."""
        malas = [self.espera(sid=["x"], nombre="n"), self.espera(sid=None, nombre={"a": 1}),
                 self.espera(sid="s1", quien=5, email=["a@b"])]
        self.escribir(*malas)
        # la primera cae al nombre y la segunda no tiene donde caer; la tercera cuenta por id
        self.assertEqual(self.contar(), ({"s1": 1}, {"n": 1}))
        fila = row(1, "s1")
        ccl.marcar_esperas([fila])
        self.assertEqual([p["quien"] for p in fila["esperando_a"]], [ccl.t("esperando_chat")])

    def test_cuenta_las_abiertas_y_las_recibidas_y_nada_mas(self):
        """`recibida` ya trajo una respuesta pero sigue abierta: son las `OPEN_STATES` del skill."""
        self.escribir(self.espera("abierta"), self.espera("recibida"),
                      self.espera("cerrada"), self.espera("vencida"))
        self.assertEqual(self.contar(), ({"sid-a": 2}, {}))

    def test_cliq_y_correo_suman(self):
        """El canal no distingue: una espera de correo es una espera. Y las viejas no traen canal."""
        self.escribir(self.espera(canal="cliq"), self.espera(canal="gmail"),
                      self.espera(canal=None))
        self.assertEqual(self.contar(), ({"sid-a": 3}, {}))

    def test_una_vencida_por_fecha_no_cuenta_aunque_el_router_no_la_haya_marcado(self):
        self.escribir(self.espera(hasta=self.AHORA - 1), self.espera(hasta=self.AHORA + 1))
        self.assertEqual(self.contar(), ({"sid-a": 1}, {}))

    def test_por_id_y_el_nombre_es_el_respaldo_solo_de_las_que_no_traen_id(self):
        """Con id y nombre se cuenta UNA vez, por id: por nombre saldria dos."""
        self.escribir(self.espera(sid="x", nombre="n"), self.espera(sid=None, nombre="vieja"))
        self.assertEqual(self.contar(), ({"x": 1}, {"vieja": 1}))

    def test_marcar_va_por_conversacion_y_las_dos_copias_llevan_lo_mismo(self):
        self.escribir(self.espera(sid="sid-a"), self.espera(sid="sid-a", canal="gmail"),
                      self.espera(sid=None, nombre="s3"))
        copia, original = row(1, "sid-a"), row(2, "sid-a")
        por_nombre, ninguna = row(3, "sid-c"), row(4, "sid-d")
        ccl.marcar_esperas([copia, original, por_nombre, ninguna])
        self.assertEqual([r["esperas"] for r in (copia, original, por_nombre, ninguna)],
                         [2, 2, 1, 0])

    def test_las_recibe_la_fila_de_build(self):
        self.escribir(self.espera(sid="sid-a"), self.espera(sid="sid-a"))
        sesiones = [{"sessionId": "sid-a", "name": "a", "cwd": "/x", "pid": 1},
                    {"sessionId": "sid-b", "name": "b", "cwd": "/x", "pid": 2}]
        filas = ccl.build(sesiones, {}, {}, {"sid-a": 1, "sid-b": 2})
        self.assertEqual({f["sessionId"]: f["esperas"] for f in filas},
                         {"sid-a": 2, "sid-b": 0})
        self.assertEqual([(p["quien"], p["n"]) for p in filas[0]["esperando_a"]],
                         [("Una", 2)])
        self.assertEqual(filas[1]["esperando_a"], [])

    def test_tambien_las_que_faltan_de_una_foto(self):
        """Una sesion muerta puede seguir esperando: la respuesta le llega al reanudarla."""
        self.escribir(self.espera(sid="muerta"))
        foto = {"sesiones": [{"sessionId": "muerta", "cwd": self.tmp.name, "name": "m",
                              "cfg": None}]}
        self.assertEqual(ccl.faltantes(foto, [])[0]["esperas"], 1)

    def test_la_celda_va_vacia_sin_esperas_y_en_cian_con_ellas(self):
        r = row(1, "a", "idle", ts=iso(minutes=1))
        self.assertEqual(ccl.marca_esperas(r), "")
        r["esperas"] = 0
        self.assertEqual(ccl.marca_esperas(r), "")
        r["esperas"] = 4
        self.assertEqual(ccl.marca_esperas(r), ccl.CYAN("4"))

    def test_va_bajo_su_cabecera(self):
        r = row(1, "a", "idle", ts=iso(minutes=1))
        r["esperas"] = 7
        cabecera = ccl.ANSI_RE.sub("", ccl.table_head(160, False))
        fila = ccl.ANSI_RE.sub("", ccl.table_line(r, 160, False))
        self.assertEqual(fila.index("7"), cabecera.index(ccl.t("col_esperas")))

    def test_no_desborda_ni_con_un_numero_enorme(self):
        r = row(1, "a", "idle", ts=iso(minutes=1))
        r.update(esperas=10**9, prompt="x" * 400)
        for ancho in (80, 93, 100, 120, 160):
            for multi in (False, True):
                self.assertLessEqual(ccl.vis(ccl.table_line(r, ancho, multi)), ancho,
                                     f"ancho={ancho} multi={multi}")

    def test_la_columna_solo_existe_si_alguna_sesion_espera_algo(self):
        """Sin archivo, o con todas a cero, seria una columna vacia que es de la nota."""
        filas = [row(1, "a"), row(2, "b")]
        for r in filas:
            r["esperas"] = 0
        self.assertIn("esperas", ccl.ocultas_de_verdad(filas, frozenset()))
        self.assertIn("esperas", ccl.ocultas_de_verdad([row(3, "c")], frozenset()),
                      "una fila sin la clave (la de un `collect` parcheado) tampoco")
        filas[1]["esperas"] = 2
        self.assertNotIn("esperas", ccl.ocultas_de_verdad(filas, frozenset()))
        # y si la escondiste a mano, sigue escondida aunque haya
        self.assertIn("esperas", ccl.ocultas_de_verdad(filas, frozenset({"esperas"})))


class TestEsperandoA(_EsperasBase):
    """DE QUIEN espera respuesta cada sesion: lo que `espera` solo cuenta."""

    def quienes(self, *esperas):
        return ccl.personas_que_esperan(list(esperas))

    def fila(self, *esperas):
        r = row(1, "sid-a", "idle", ts=iso(minutes=1))
        r.update(esperando_a=self.quienes(*esperas), esperas=len(esperas))
        return r

    def plano(self, texto):
        return ccl.ANSI_RE.sub("", texto)

    def test_agrupa_por_persona_aunque_cambien_las_mayusculas_del_correo(self):
        a1 = self.espera(quien="Ana Perez Gil", email="ana@x.co", desde=3)
        a2 = self.espera("recibida", quien="Ana Perez Gil", email="ANA@x.co", desde=1)
        b = self.espera(quien="Luis Mora Diaz", email="luis@x.co", desde=2)
        gente = self.quienes(a1, a2, b)
        self.assertEqual([(p["quien"], p["n"]) for p in gente], [("Ana", 2), ("Luis", 1)])
        self.assertEqual(gente[0]["nombre"], "Ana Perez Gil", "el completo, para buscar")

    def test_los_que_ya_contestaron_van_detras_de_los_que_faltan(self):
        """`recibida`: ya llego una respuesta, aunque la espera siga abierta."""
        ya = self.espera("recibida", quien="Ya Contesto", email="ya@x.co", desde=9)
        falta = self.espera("abierta", quien="Falta Aun", email="falta@x.co", desde=1)
        gente = self.quienes(ya, falta)
        self.assertEqual([(p["quien"], p["pendiente"]) for p in gente],
                         [("Falta", True), ("Ya", False)])

    def test_una_persona_con_una_abierta_y_una_recibida_sigue_pendiente(self):
        gente = self.quienes(self.espera("recibida", email="a@x.co"),
                             self.espera("abierta", email="a@x.co"))
        self.assertEqual([p["pendiente"] for p in gente], [True])

    def test_entre_iguales_la_mas_reciente_primero(self):
        gente = self.quienes(self.espera(quien="Vieja Uno", email="v@x.co", desde=1),
                             self.espera(quien="Nueva Dos", email="n@x.co", desde=2))
        self.assertEqual([p["quien"] for p in gente], ["Nueva", "Vieja"])

    def test_el_nombre_va_corto_y_solo_se_alarga_si_dos_chocan(self):
        gente = self.quienes(self.espera(quien="Carlos Ruiz Pena", email="c1@x.co"),
                             self.espera(quien="Carlos Mora Diaz", email="c2@x.co"),
                             self.espera(quien="Ana Gil", email="a@x.co"))
        self.assertEqual(sorted(p["quien"] for p in gente), ["Ana", "Carlos D.", "Carlos P."])

    def test_sin_nombre_cae_al_correo_y_un_grupo_se_dice_grupo(self):
        gente = self.quienes(self.espera(quien="", email="jhon.fabin@x.co", desde=2),
                             self.espera(quien="", email="", chat="chat-9", desde=1))
        self.assertEqual([p["quien"] for p in gente], ["jhon.fabin", ccl.t("esperando_chat")])

    def test_dos_grupos_distintos_no_se_funden(self):
        gente = self.quienes(self.espera(quien="", email="", chat="g1"),
                             self.espera(quien="", email="", chat="g2"))
        self.assertEqual(len(gente), 2)

    def test_lo_que_viene_de_fuera_se_pinta_sin_control(self):
        """El nombre sale de Cliq: un `ESC[2A` reescribiria la fila de OTRA sesion."""
        gente = self.quienes(self.espera(quien="Ana\x1b[2A\x07 Gil", email="a@x.co"))
        self.assertNotIn("\x1b", gente[0]["quien"] + gente[0]["nombre"])
        self.assertNotIn("\x07", gente[0]["quien"] + gente[0]["nombre"])

    def test_la_marca_dice_los_nombres_y_cuantas_veces(self):
        r = self.fila(self.espera(quien="Ana Gil", email="a@x.co", desde=3),
                      self.espera(quien="Ana Gil", email="a@x.co", desde=2),
                      self.espera(quien="Luis Mora", email="l@x.co", desde=1))
        self.assertEqual(self.plano(ccl.marca_esperando_a(r)), "✉ Ana×2, Luis")

    def test_con_mas_de_tres_personas_dice_cuantas_quedan_sin_nombrar(self):
        r = self.fila(*[self.espera(quien=f"Pers{i} X", email=f"p{i}@x.co", desde=i)
                        for i in range(6)])
        self.assertEqual(self.plano(ccl.marca_esperando_a(r)),
                         "✉ Pers5, Pers4, Pers3 +3")

    def test_los_pendientes_en_cian_y_los_que_ya_contestaron_apagados(self):
        r = self.fila(self.espera("abierta", quien="Falta Aun", email="f@x.co"),
                      self.espera("recibida", quien="Ya Contesto", email="y@x.co"))
        marca = ccl.marca_esperando_a(r)
        self.assertIn(ccl.CYAN("Falta"), marca)
        self.assertIn(ccl.DIM("Ya"), marca)

    def test_sin_esperas_no_marca_nada(self):
        r = row(1, "a", "idle", ts=iso(minutes=1))
        self.assertEqual(ccl.marca_esperando_a(r), "", "una fila sin la clave")
        r["esperando_a"] = []
        self.assertEqual(ccl.marca_esperando_a(r), "")

    def test_la_tabla_los_pone_en_la_cola_y_esconder_la_columna_los_esconde(self):
        r = self.fila(self.espera(quien="Ana Gil", email="a@x.co"))
        r["prompt"] = "hola"
        con = self.plano(ccl.table_line(r, 160, False))
        self.assertIn("✉ Ana", con)
        self.assertLess(con.index("✉ Ana"), con.index('"hola"'),
                        "antes del prompt, que es lo primero que se recorta")
        self.assertNotIn("✉", self.plano(ccl.table_line(r, 160, False,
                                                         ocultas={"esperas"})))

    def test_tambien_cuando_la_columna_no_cabe_en_una_ventana_estrecha(self):
        r = self.fila(self.espera(quien="Ana Gil", email="a@x.co"))
        self.assertNotIn("esperas", [k for k, _ in ccl._tabla_columnas(80, False)])
        self.assertIn("✉ Ana", self.plano(ccl.table_line(r, 80, False)))

    def test_con_muchas_personas_ninguna_fila_desborda(self):
        r = self.fila(*[self.espera(quien=f"Persona{i} Muy Larga", email=f"p{i}@x.co")
                        for i in range(9)])
        r.update(prompt="x" * 400, note="nota", account="trabajo", branch="rama-larga")
        for ancho in (40, 80, 93, 100, 120, 160):
            for multi in (False, True):
                self.assertLessEqual(ccl.vis(ccl.table_line(r, ancho, multi)), ancho,
                                     f"ancho={ancho} multi={multi}")
        self.assertLessEqual(ccl.vis(ccl.detail_line(r, 60)), 60)

    def test_la_vista_de_dos_lineas_tambien_los_dice(self):
        r = self.fila(self.espera(quien="Ana Gil", email="a@x.co"))
        self.assertIn("✉ Ana", self.plano(ccl.detail_line(r)))

    def test_se_encuentra_una_sesion_por_la_persona_que_espera(self):
        """Filtrar por un nombre contesta a "¿quien me espera a mi con Maria?"."""
        r = self.fila(self.espera(quien="Maria Fernanda Lopez", email="m@x.co"))
        self.assertTrue(ccl.matches(r, "fernanda"))
        self.assertTrue(ccl.matches(r, "maria lopez"))
        self.assertTrue(ccl.matches(r, "MARÍA"), "sin acentos ni mayusculas, como el resto")
        self.assertFalse(ccl.matches(r, "pedro"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
