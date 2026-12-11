---
capacidad: wsl-tmux-jump
estado: aprobada
modo: prospectivo
rutas:
  - ccl
  - install.sh
  - test_ccl.py
  - test_panel.py
  - README.md
  - README.es.md
  - TODO.md
ultima_verificacion_commit: 89678dc
ultima_verificacion_fecha: 2026-11-30
---

# 006 · `ccl` en WSL, saltando por tmux

> **Aprobada el 2026-11-30**: el dueño del repo cerró las decisiones (ver *Decisiones*). Lo lleva
> Jhonatan Ibarra (`jhondil`), que trabaja en Windows con WSL. Lo de *Estado actual* está
> verificado en un contenedor Ubuntu 24.04 (tmux 3.4, Python 3.12) con el `ccl` de `c44f1ce`, que
> no cambió hasta `89678dc`. **En un WSL de verdad no se ha probado nada todavía**: esa es la
> primera tanda de trabajo (ver *Plan de pruebas*).

## Qué se pide

Que `ccl` funcione en WSL: listar las sesiones, el panel y **saltar a una sesión**. El usuario
fijó el alcance el 2026-11-26: el salto va **por tmux dentro de WSL**. Windows Terminal y Windows
nativo quedan fuera (ver *Fuera de alcance*).

## Por qué tmux y no Windows Terminal

WSL es Linux: `termios`, `tty`, `ps` y los ptys existen, así que el panel ya debería funcionar,
porque el CI lo prueba en Ubuntu en cada push. Lo que no hay es el equivalente de AppleScript. Windows
Terminal no expone qué pestaña tiene cada pty, así que no hay forma de ir de «la sesión con el
`pts/3`» a «la pestaña 4». Dentro de tmux, en cambio, cada sesión de Claude es un panel con su
tty, y tmux sí sabe llevar el cliente a ese panel. Es la misma pieza que ya funciona en macOS
(ver «Sesiones dentro de tmux» en `CLAUDE.md`). Lo que falla es solo cómo se reconoce un tty y
qué se hace al final del salto.

## Estado actual en Linux (verificado)

| Pieza | Qué pasa hoy | Dónde |
|---|---|---|
| `install.sh` | **Se niega a instalar**: sale con `This is macOS only` si `uname` no es `Darwin` | `install.sh`, primera comprobación |
| `get_iterm_map()`, `get_terminal_map()` | Devuelven `{}` sin fallar: `_consultar()` se traga que no exista `osascript` | `ccl` |
| `get_procesos()` | Funciona. `ps` da `pts/N`, y `?` (no `??`) para los procesos sin tty, que entran en el mapa como `"?"` | `ccl`, `get_procesos` |
| `get_tmux_map()` | **Devuelve `{}` siempre.** tmux da `/dev/pts/N` y `TTY_RE` solo acepta `tty[a-z]*\d+` (el formato de macOS): todas las líneas se descartan | `ccl`, `TTY_RE` y `get_tmux_map` |
| `focus()` con fila de tmux | Aun arreglando la regex, falla: `row["ventana"]` es `None` porque no hay mapa de iTerm, y entra en la rama de «tmux sin cliente», que llama a `pestaña_nueva()` → `osascript`. Sale `Couldn't focus: [Errno 2] No such file or directory: 'osascript'` | `ccl`, `focus` y `build` (donde se asigna `ventana` a las filas de tmux) |
| Filas fuera de tmux | Salen todas con ⚠ («no encuentro la ventana»), porque ninguna tiene ventana | `ccl`, `build` |
| Textos | Hablan de iTerm (`no_esta_en_iterm`, `aviso_sin_iterm`, `enganchada` «en una pestaña nueva») | `ccl`, `TEXTOS` |

Lo que **no** se pudo verificar en el contenedor y queda para WSL: si `claude agents --cwd ~ --json`
existe y devuelve los mismos campos en el Claude Code de Linux, y qué teclas y eventos de ratón
deja pasar Windows Terminal.

## Diseño

Todo lo nuevo se activa cuando **no existe `osascript`** (`shutil.which`), igual que tmux y
Hammerspoon se detectan por si están. No se mira `sys.platform`. En Mac no cambia nada
(decisión 1).

1. **`TTY_RE` acepta `pts/N`**: `(?:/dev/)?(?:tty[a-z]*\d+|pts/\d+)`. Con eso el mapa de tmux sale
   bien. Verificado en el contenedor: `{'pts/0': ('s1:0.0', 's1', ''), …}`. Ojo, que `TTY_RE`
   también valida los ttys que devuelve el AppleScript (`_parsear_mapa`): la trampa de los
   `text item delimiters` de `CLAUDE.md` depende de que una cadena pegada
   (`/dev/ttys035/dev/ttys036`) **no** case. Hace falta un test que lo siga fijando con la regex
   nueva.
2. **Saltar a una sesión de tmux que tiene cliente enganchado**: después de `select-window` y
   `select-pane`, `tmux switch-client -c /dev/<cliente> -t <sesion>`.
   - Si `ccl` corre dentro de tmux y ese cliente es el suyo, el salto se ve en el momento. **Es
     el modo de uso recomendado en WSL**, y el README lo dice.
   - Si el cliente está en otra pestaña de Windows Terminal, la sesión cambia en esa pestaña,
     pero Windows Terminal no salta a ella. `ccl` dice en qué sesión de tmux está, para ir a mano.
     **Superado por la ampliación de Windows Terminal** (ver *Implementación*): con `wt.exe` se
     trae esa pestaña al frente, y sin `wt.exe` se cambia el cliente propio.
3. **Saltar a una sesión de tmux sin cliente (detached)**:
   - Con `ccl` dentro de tmux (`$TMUX`): `switch-client -t <sesion>` sobre el cliente actual.
     Nunca `tmux attach` desde dentro de tmux, que anidaría una sesión dentro de otra.
   - Con `ccl` fuera de tmux: un mensaje con `tmux attach -t <sesion>`, no el `Errno 2`.
4. **Reanudar con `--recent` y `--saved`**: `pestaña_nueva()` gana una rama de tmux.
   - Dentro de tmux: `tmux new-window -c <cwd>` y `send-keys -l` con la orden, más `Enter`. Es el
     equivalente del `write text` de iTerm: al salir de Claude queda un shell, como en Mac. La
     orden va como argumento de `tmux`, nunca interpolada en un comando de shell propio. Lleva
     una ruta sacada del transcript, y se mantiene la capa de `shlex.quote` que ya tiene.
   - Fuera de tmux: se imprime la orden para copiarla.
5. **`--restore`**: no intenta nada. Dice que en este sistema no está soportado y remite a
   `--recent`. `abrir_ventana_con_pestañas()` se queda solo para Mac.
6. **`get_procesos()` ignora `?`**, igual que ya ignora `??`.
7. **`install.sh`** deja pasar Linux con un aviso: en Linux el salto solo funciona dentro de tmux.
8. **Textos**: el ⚠ se queda (decisión 2). Los avisos que hablan de iTerm (`aviso_sin_iterm`,
   `no_esta_en_iterm`) tienen en Linux una variante que dice que la sesión está fuera de tmux y
   que `ccl` solo salta a sesiones de tmux. `enganchada` («en una pestaña nueva») no aplica.
   Hacen falta textos nuevos para el salto por `switch-client`, para la orden impresa y para
   `--restore`. Todos se añaden a la vez en inglés y en español (skill `i18n-y-demo`).
9. **Documentación**: «Limitations» y «What's missing» en los dos README a la vez, y la sección
   «Support Windows» de `TODO.md` (que hoy habla de Windows nativo y no menciona WSL).

**Los tests fijan con un mock si existe `osascript`.** El CI corre en Ubuntu, donde no está, y en
macOS, donde sí. Un test que dependa del sistema real pasaría en uno y fallaría en el otro.

## Plan de pruebas en WSL (primera tanda, antes de tocar código)

Clonar **dentro del sistema de archivos de WSL** (`~/…`), no en `/mnt/c/…`. Si git en Windows
convierte los finales de línea a CRLF, el shebang se rompe (`/usr/bin/env: 'python3\r'`). Además,
`/mnt/c` es mucho más lento. Hace falta Claude Code instalado **dentro de WSL**, con la sesión
iniciada.

1. `python3 --version`, `tmux -V`, `claude --version`, `uname -r` (para saber si es WSL1 o WSL2).
2. Las dos suites: `python3 test_ccl.py` y `CCL_TEST_LENTO=2 python3 test_panel.py`. Deberían
   pasar como en el CI de Ubuntu. Si alguna falla, eso es lo primero que hay que contar.
3. `claude agents --cwd ~ --json` con dos o tres sesiones abiertas: ¿existe el comando? ¿Trae
   `pid`, `sessionId`, `status`, `cwd`, `startedAt`? Al compartirlo, sin el contenido de los
   prompts.
4. `./ccl --list` con sesiones en pestañas de Windows Terminal sin tmux. Se espera que salgan
   todas con ⚠.
5. El panel (`./ccl`) en Windows Terminal, con `CCL_DEBUG=/tmp/ccl.log ./ccl`: flechas, filtro,
   Enter, `Ctrl-T`, `Ctrl-G`, `Ctrl-P`, `Ctrl-N`, `Ctrl-E`, `Alt-1…9`, clic y doble clic, y
   cambiar el tamaño de la ventana. Anotar las teclas que no llegan, mirando en el log si
   aparecen. Si una tecla no está en el log, la intercepta Windows Terminal y no es un fallo de
   `ccl`.
6. Sesiones de Claude dentro de tmux, una por ventana, y `./ccl --list`. Hoy debería salir sin el
   destino de tmux (es lo que arregla el punto 1 del diseño).
7. `./install.sh`. Hoy debería negarse.

Si los resultados contradicen algo de *Estado actual* o del *Diseño*, se corrige la spec antes de
implementar. Después se implementa en una rama con PR.

## Resultados de la primera tanda (WSL2 real, 2026-12-01)

Medidos por Jhonatan Ibarra en su WSL2 (Ubuntu, `6.18.58.1-microsoft-standard-WSL2`) con Windows Terminal.
**Ninguno contradice *Estado actual* ni el *Diseño*.**

| Prueba | Resultado |
|---|---|
| 1. Versiones | Python 3.14.4, tmux 3.6, Claude Code 2.1.332 (la spec se verificó con 3.12 y tmux 3.4); sin `osascript` ni Hammerspoon |
| 2. Suites | `test_ccl.py` 533 OK; `test_panel.py` 146 OK, pero **338 s** (con `CCL_TEST_LENTO=2` pasaría de 10 min) |
| 3. `claude agents --cwd ~ --json` | Existe. Trae `pid`, `sessionId`, `status`, `cwd`, `startedAt`, y además `name`, `kind`, `id`, `state` y, a veces, `waitingFor` |
| 4. `./ccl --list` sin tmux | Todas las filas con ⚠, como se esperaba |
| 5. Panel en Windows Terminal | Flechas, `Enter`, `Esc`, `Tab`, `Ctrl-T/N/G/P/E` y ratón llegan bien (miradas en el log de `CCL_DEBUG`). **`Alt-1…9` no llega como `Alt`** (ver abajo) |
| 6. Mapa de tmux | `get_tmux_map()` devolvía `{}`: tmux da `/dev/pts/21` y `TTY_RE` no lo aceptaba |
| 7. `./install.sh` | Se negaba: `This is macOS only` |

**Hallazgo: en este terminal, `Alt` + dígito llega como el carácter de control con ese número.** Medido con
`cat -v`: `Alt-1` da `^A` y `Alt-2` da `^B`; por tanto `Alt-3` es `^C` y `ccl` lo lee como `Ctrl-C`, o sea
**sale** (`Alt-4` es `Ctrl-D`, que también sale; `Alt-5` es `Ctrl-E`, `Alt-7` es `Ctrl-G`, `Alt-9` es `Tab`).
`ccl` no puede distinguir `Alt-3` de `Ctrl-C`. **No se remapea**: tratar `\x03` como `Alt-3` rompería la salida con
`Ctrl-C`. Se documenta en los README, y para saltar por número quedan escribirlo + `Enter` y `ccl <n>`.

**Hallazgo: en la terminal integrada de VS Code, `Ctrl-G`, `Ctrl-P` y `Ctrl-E` no llegan** (VS Code los usa para
sus comandos: ir a un directorio reciente y *Quick Open*). Quien use `ccl` ahí necesita
`terminal.integrated.sendKeybindingsToShell`. No pasa en Windows Terminal.

**Sin medir:** el cambio de tamaño de la ventana (`ccl` no lo registra en el log de `CCL_DEBUG`, así que solo se
confirma a ojo) y las sesiones de Claude reales dentro de tmux (el mapa y el salto se verificaron con un servidor
de tmux 3.6 de verdad, no con sesiones de Claude).

## Implementación

Construida en `feat/wsl-tmux`, en el orden de *Diseño*. Lo que difiere o se añadió:

- `hay_osascript()` (mira el PATH con `shutil.which`) es lo que activa todo lo nuevo, y es una función aparte para
  que los tests la **fijen con un mock**: la suite da lo mismo con y sin `osascript` en el PATH (CI de Ubuntu y de
  macOS). Los tests antiguos que describen el AppleScript lo fijan a `True`.
- `pestaña_nueva` gana el parámetro `cwd`, que solo usa la rama de tmux, y devuelve `ORDEN_IMPRESA` (2) cuando no
  abrió nada y quien llama debe enseñar la orden. La ventana de tmux se crea con `-P -F '#{window_id}'` para
  escribir en ELLA y no en la ventana activa, y `send-keys` lleva `--` para que una orden que empezara por `-` no
  se leyera como opción. Verificado contra un tmux 3.6 real: la ventana nace en el directorio (con espacios y
  comillas) y la orden se ejecuta.
- Para el salto con cliente enganchado, `ccl` sabe si el cliente es el suyo comparando la sesión de su panel
  (`$TMUX_PANE`) con la de la fila. Si no lo es, el mensaje dice en qué pestaña cambió y la sesión de tmux.
- El texto de éxito del panel lleva ` · tmux <sesion>` sin osascript, para poder ir a mano.
- **Punto que dejo a decisión del dueño:** el punto 2 usa el cliente de la sesión *destino* (`-c` del cliente al
  que esa sesión está enganchada). Si `ccl` corre en la sesión A y el destino está en la sesión B enganchada en otra
  pestaña, el cliente de `ccl` no sigue. Se puede añadir un `switch-client -t B` sobre el cliente actual; no lo hice
  porque la spec no lo pide y movería dos clientes a la vez.

## Ampliación: pestañas de Windows Terminal

Pedida después de la primera tanda, al comprobar en WSL real que «Enter» sobre una sesión enganchada
en otra pestaña cambiaba allí y no se veía nada. Lo de *Fuera de alcance* sobre `wt.exe` quedó
revisado: sí hay forma de pasar de sesión de tmux a pestaña, **poniéndole título a la pestaña**.
Se activa con `hay_wt()` (`WSL_DISTRO_NAME` y `wt.exe` en el PATH), función aparte para que los
tests la fijen, como `hay_osascript`.

- **`_rotular_sesion(sesion)`** pone `set-titles on` y `set-titles-string ccl:<sesion>` solo en esa
  sesión de tmux (opciones de sesión, no globales), para que su pestaña se llame `ccl:<sesion>` en
  vez de «Ubuntu». Es lo único que une una pestaña con una sesión.
- **`_enfocar_pestana_wt(sesion)`** busca por UI Automation (`powershell.exe -EncodedCommand`, en
  UTF-16LE y base64) un `TabItem` con ese título en las ventanas `CASCADIA_HOSTING_WINDOW_CLASS`,
  lo selecciona y trae su ventana al frente. El título viaja por el entorno (`CCL_TAB` + `WSLENV`),
  **nunca dentro del script**: sale de tmux, o sea de fuera. `wt.exe focus-tab` solo acepta un
  índice y `ccl` no sabe cuál es el de cada pty.
- **`_pestana_wt(sesion)`** abre `wt.exe -w 0 new-tab wsl.exe -d <distro> -- tmux attach -t <sesion>`,
  como lista de argumentos y sin shell.
- **Orden en `_focus_sin_osascript`**: tras `select-window` y `select-pane`, si hay `wt.exe` y la
  sesión no es la de `ccl`: se rotula; si tiene cliente enganchado se intenta enfocar su pestaña; si
  no se encuentra (o está suelta) se abre una nueva. Saltar a la sesión propia es un `switch-client`
  normal, porque su cliente ya está delante.
- **Sin `wt.exe`**, dentro de tmux, el salto a una sesión enganchada en otra pestaña **cambia el
  cliente de `ccl`** (`switch-client -t`, sin `-c`): mover el cliente ajeno no se ve y parecía que
  Enter no hacía nada. Esto **sustituye** al texto `salto_tmux_otra_pestana` en ese caso, que solo
  queda fuera de tmux.
- **Texto nuevo `pestana_wt`** («abierta en una pestaña nueva de Windows Terminal»), en los dos
  idiomas.
- **Limitaciones**: cuesta unas décimas de segundo; una pestaña renombrada a mano deja de
  encontrarse y se abre otra; y si hay dos ventanas de Windows Terminal, la nueva va a la ventana 0.
  **Sin verificar en un WSL real con varias pestañas** al escribir esto: los tests fijan los
  argumentos con mocks, pero el comportamiento de UI Automation hay que comprobarlo a ojo.

## Decisiones

Las cerró el dueño del repo el 2026-11-30.

1. **En Mac no cambia nada.** El `switch-client` del punto 2 solo se usa donde no existe
   `osascript`. En Mac, una sesión de tmux cuyo cliente está en un terminal que `ccl` no controla
   (VS Code, Ghostty, kitty) sigue abriendo una pestaña de iTerm con un segundo `attach`. Con
   `switch-client` cambiaría lo que muestra ese terminal, pero sin AppleScript no hay forma de
   traerlo al frente, y Enter parecería no hacer nada. El borrador decía que el punto 2 no
   necesitaba comprobar la plataforma, y por este caso sí la necesita.
2. **El ⚠ se queda y cambia el texto del aviso.** Con la regex arreglada, en WSL solo lo llevan
   las sesiones que están fuera de tmux, que son justo las que Enter no alcanza. El aviso dice por
   qué y qué hacer, en vez de «no encuentro la ventana». Sin tmux lo llevan todas, pero ese no es
   el modo de uso soportado en WSL, y no merece una regla para esconderlo.
3. **`--recent` y `--saved` entran; `--restore` no.** En WSL la caída más probable es un
   `wsl --shutdown` o un reinicio de Windows, que matan también tmux, y es justo el caso para el
   que existe `--recent`. `--restore` devuelve cada sesión a su ventana, su pestaña y su
   escritorio, algo que solo tiene sentido en Mac. En WSL, la recuperación ya la cubre `--recent`.
4. **`?` se ignora igual que `??`.** Hoy entra en el mapa como si fuera un tty y aparece en los
   avisos donde debería decir «proceso muerto».

## Fuera de alcance

- **Windows Terminal** — *revisado, ver «Ampliación»*: ya se abre una pestaña con `wt.exe` y se
  trae al frente la existente por su título. Sigue fuera: elegir la ventana de Windows Terminal
  (siempre la 0) y cualquier otro terminal de Windows.
- **Windows nativo** (sin WSL): no hay `termios`. `TODO.md` lo detalla.
- **`--restore` en WSL** (decisión 3).
- **`-w` desde un atajo global de Windows**: no hay un equivalente a Hammerspoon o Raycast en el
  diseño.
- **Escritorios (Spaces)**: son de macOS, y `_hs()` ya devuelve `None` sin Hammerspoon.
