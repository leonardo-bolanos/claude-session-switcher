# claude-session-switcher

[![CI](https://github.com/leonardo-bolanos/claude-session-switcher/actions/workflows/ci.yml/badge.svg)](https://github.com/leonardo-bolanos/claude-session-switcher/actions/workflows/ci.yml)
![macOS](https://img.shields.io/badge/macOS-iTerm2-black)
![Python](https://img.shields.io/badge/python-3.7%2B-blue)
![dependencias](https://img.shields.io/badge/dependencias-ninguna-brightgreen)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-green)](LICENSE)

**Un panel para todas tus sesiones de Claude Code, y un atajo para saltar a la ventana de iTerm2
que tiene cada una.**

*[Read this in English](README.md)*

Si trabajas con varias sesiones de Claude Code abiertas a la vez —una por repo, varias por
repo— llega un punto en que no sabes cuál está en qué pestaña, ni cuál dejaste a medias.
`ccl` las lista todas con lo que estaban haciendo, y con `Enter` te lleva a su ventana.

![ccl en acción](demo.svg)

Cada sesión muestra su rama, modelo, nivel de `effort`, cuánto lleva de contexto y el último prompt
que le diste, para que reconozcas en cuál estabas sin tener que entrar. La tabla añade el modelo
que, según Haiku, le conviene a cada una. El número de la izquierda
es fijo: lo tecleas y saltas.

```bash
ccl        # panel interactivo
ccl -w     # salta a la sesión que llevas más tiempo sin atender
```

## Por qué existe

Claude Code no tiene forma nativa de ver todas tus sesiones interactivas:

| Alternativa | Por qué no sirve |
|---|---|
| `claude agents` (panel oficial) | Solo muestra agentes en **background**. Tus sesiones de terminal no aparecen ahí |
| App de escritorio, sesiones paralelas | Existen, y están bien — pero solo ve las sesiones que abrió **ella**, en sus propios paneles |
| Gestores de sesiones (cmux, Clave, Claude Squad…) | Son dueños de las sesiones: las arrancas dentro de su terminal, su app o sus worktrees |
| Dashboard desde el móvil | Pedido en el issue [#35607](https://github.com/anthropics/claude-code/issues/35607), **cerrado como "not planned"** |

El patrón se repite: para que algo vea una sesión, tiene que haberla arrancado él. `ccl` va al
revés — encuentra las que arrancaste **tú**, donde las arrancaste, y mueve tu foco a la ventana
real de iTerm2. No te pide mudarte.

La única fuente que las ve todas es `claude agents --json`, que no tiene interfaz. `ccl` es esa
fuente, con interfaz y con el salto a la ventana correcta.

## Requisitos

- **macOS** y **iTerm2 o Terminal.app** — el salto de ventana usa AppleScript, y las dos están
  soportadas. Las sesiones en cualquier otra terminal (VS Code, Ghostty, Warp…) se siguen listando
  con todos sus datos, pero marcadas con ⚠: no se puede saltar a ellas porque esas apps no exponen
  ninguna forma de direccionar una pestaña.
- **Linux / WSL** — no hay AppleScript, así que el salto va por **tmux**: corre `ccl` y tus sesiones
  de Claude dentro de tmux, y `Enter` cambia el cliente de tmux a esa sesión (`tmux switch-client`).
  Las sesiones fuera de tmux se listan pero salen marcadas con ⚠: ahí `ccl` solo salta a sesiones
  de tmux. Con Windows Terminal (`wt.exe` en el PATH, que en WSL2 lo está por defecto) una sesión
  que vive en otra pestaña se trae al frente, o se abre en una pestaña nueva con `tmux attach` si no
  hay ninguna. Verificado en WSL2 (Ubuntu) con Windows Terminal.
- **Python 3.7+** (por `datetime.fromisoformat`). Sin dependencias externas.
- **Claude Code** v2.1.139 o superior (cuando apareció `claude agents`).

## Instalación

```bash
brew install leonardo-bolanos/tap/ccl
```

O, como es un solo archivo y no tiene dependencias, descárgalo y dale permiso de ejecución:

```bash
mkdir -p ~/.local/bin
curl -fsSL -o ~/.local/bin/ccl https://raw.githubusercontent.com/leonardo-bolanos/claude-session-switcher/master/ccl
chmod +x ~/.local/bin/ccl
```

Luego asegúrate de que `~/.local/bin` está en tu `PATH`. Sin clonar, sin instalador, sin nada más
que instalar.

**No** es un `curl | sh`, y es a propósito: así puedes leer el archivo antes de darle permiso para
ejecutarse. Son ~2.000 líneas de Python y todos los subprocesos que lanza están a la vista.

<details>
<summary>Desde un clon — para contribuir, o para mantenerlo al día con <code>git pull</code></summary>

```bash
git clone https://github.com/leonardo-bolanos/claude-session-switcher.git
cd claude-session-switcher
./install.sh
```

El instalador crea un symlink en `~/.local/bin/ccl` y te imprime la función de shell que debes
añadir a tu `.zshrc` o `.bashrc`. **No modifica tu shell por su cuenta.** A mano es una línea:

```bash
ln -sf "$PWD/ccl" ~/.local/bin/ccl        # asegúrate de que ~/.local/bin está en tu PATH
```

</details>

## Uso

```bash
ccl              # panel interactivo
ccl --list       # listado estático de una pasada (útil en scripts)
ccl 7            # salta directo a la sesión número 7
ccl -w           # salta a la sesión que llevas más tiempo sin atender
ccl -w2          # ídem, la segunda de la cola de ESPERANDO
ccl --table      # una línea por sesión, en columnas
ccl --projects   # agrupadas por proyecto, con una pestaña por proyecto (también -p)
ccl --recent     # las que murieron con tu terminal — para reanudarlas
ccl --recent --list   # solo verlas, sin tocar nada
ccl --save       # antes de reiniciar el terminal: apunta qué hay abierto, y dónde
ccl --restore    # después: las devuelve a sus ventanas y escritorios
ccl --saved      # el panel, con las guardadas que aún no han vuelto en gris
ccl --version    # imprime la versión
```

### Teclas del panel

| Tecla | Acción |
|---|---|
| `↑` `↓` | Mover selección |
| `PgUp` `PgDn` | Media página |
| `Enter` | Abrir esa sesión (enfoca su ventana y pestaña de iTerm) |
| `1` `2` … | Teclear el número de sesión; `⌫` corrige, `Enter` confirma |
| `⌥1` … `⌥9` | Saltar a la 1ª, 2ª … de **ESPERANDO**, sin confirmar |
| `Ctrl-N` | Escribir **tu propia nota** sobre esta sesión (`←` `→` `Inicio` `Fin` mueven el cursor) |
| `Ctrl-P` | **Pausar** esta sesión: espera a otro, no a ti (se quita sola cuando le vuelves a escribir) |
| `Ctrl-T` | Cambiar a la **vista de tabla**: una línea por sesión, en columnas |
| `Ctrl-E` | Elegir qué **columnas** enseña la tabla (se recuerda) |
| `Ctrl-G` | Agrupar **por proyecto** en vez de por estado |
| `←` `→` | En la vista por proyecto, cambiar de **pestaña**: Todas y una por proyecto |
| `Shift-←` `Shift-→` | Mover la pestaña actual — o **arrastrarla** con el ratón |
| `Ctrl-O` | Ver las sesiones que puedes **reanudar** — las que murieron con su terminal |
| clic | Seleccionar esa sesión · en una pestaña, ir a ella |
| doble clic | Abrirla, igual que `Enter` |
| rueda | Mover la selección |
| cualquier letra | **Filtrar** por nombre, repo, proyecto, rama, cuenta o nota |
| `Ctrl-R` | Forzar refresco |
| `?` | **Ayuda** con todos los atajos |
| `esc` | Limpia el filtro; si no hay filtro, sale |
| `q` | Salir (si no estás filtrando — con filtro activo es texto) |

La interfaz sigue **tu locale**: en español si tu `LANG` lo dice, y en inglés en caso contrario.
Se puede forzar con `CCL_LANG=es` / `CCL_LANG=en`.

El panel **se refresca solo** y **no se cierra al saltar**: vuelves a la lista con una
confirmación de a dónde fuiste.

### Vistas

`Ctrl-T` cambia la lista de dos líneas de arriba por **una línea por sesión, en columnas**, con el
estado como columna en vez de como cabecera de grupo — caben más o menos el doble en pantalla.
`ccl --table` arranca así.

![la vista de tabla](table.svg)

`Ctrl-G` agrupa por **proyecto** en vez de por estado, en cualquiera de las dos vistas: todas las
de `support_agent` juntas, y cada proyecto con un resumen de lo que trabaja y lo que espera. Bajo
la cabecera aparece una barra de pestañas — `←` `→` pasan de *Todas* a un proyecto cada vez, o
un clic en la que quieras.
`ccl --projects` arranca así.

```
  22 sesiones · 4 activas · 7 proyectos
‹  emaus 3 │ Luna 1 │ NewCariAI 4 │ support_agent 7 │ system 1

  TRABAJANDO (2)
[17] deepseek cambia precios              hace 6m ⚡2
```

`PAUSADAS` es una marca tuya (`Ctrl-P`) para las sesiones que esperan a otro: salen de la cola de
ESPERANDO, así que `⌥1`…`⌥9` y `ccl -w` se las saltan.

<details>
<summary><b>Ir a la que te está esperando</b> — incluido un atajo global</summary>

`-w` salta a la N-ésima sesión del grupo **ESPERANDO**, en el mismo orden en que las pinta el
panel (actividad más reciente primero). No necesita TTY ni abrir el panel, así que está pensado
para colgarlo de un **atajo global**. Con Hammerspoon:

```lua
-- ⌃⌘1 … ⌃⌘9 : salta a la 1ª, 2ª … sesión esperando, desde cualquier app
local ccl = os.getenv("HOME") .. "/.local/bin/ccl"
for n = 1, 9 do
  hs.hotkey.bind({ "ctrl", "cmd" }, tostring(n), function()
    if not hs.fs.attributes(ccl) then
      hs.alert.show("ccl no está en " .. ccl)
      return
    end
    hs.task.new(ccl, nil, { "-w" .. n }):start()
  end)
end
```

`⌃⌘` en vez de `⌘` a secas porque `⌘1..9` ya cambia de pestaña en iTerm2, en el navegador y en
media docena de apps más; robárselo a todas para esto no vale la pena.

**No hace falta envolverlo en un shell de login.** Un lanzador arranca el proceso con el PATH
mínimo de launchd (`/usr/bin:/bin:/usr/sbin:/sbin`), donde `claude` no está — con npm bajo nvm
vive en `~/.nvm/versions/node/<versión>/bin`, que además cambia al actualizar Node. `ccl` lo
busca por su cuenta en las ubicaciones habituales (ver `CLAUDE_EXTRA` en el script), así que
`hs.task` vale tal cual; `zsh -ic` costaba ~0,7 s por pulsación.

Dentro del panel, `⌥1` … `⌥9` hacen lo mismo. `⌥1..9` cuenta siempre sobre la **lista completa,
ignorando el filtro activo**: la tecla significa «sácame de aquí, a la que me espera», y si
contara sobre lo filtrado el mismo número llevaría a sesiones distintas según lo que tuvieras
escrito.

**Para que `⌥` llegue al programa** hay que poner **Left Option key: `Esc+`** en iTerm2
(Settings → Profiles → Keys). Sin eso, `⌥1` produce un símbolo (`¡`) y el panel lo trata como
texto de filtro. `⌘1..9` no puede usarse: iTerm2 se lo queda para cambiar de pestaña y nunca
llega a `ccl` — si lo prefieres, mapea `⌘N` → *Send Escape Sequence* `N` y funcionará igual, a
costa de perder el cambio de pestaña.

</details>

<details>
<summary><b>De vuelta a su escritorio</b> — opcional, necesita Hammerspoon</summary>

Cuando `ccl` reanuda una sesión muerta o engancha una de tmux suelta, la ventana nueva caería
donde macOS quisiera. Si tienes [Hammerspoon](https://www.hammerspoon.org), `ccl` recuerda en qué
Space (escritorio) vivía cada sesión y la devuelve ahí.

**No mueve ninguna ventana.** `hs.spaces.moveWindowToSpace` está roto desde macOS 15 —devuelve
`true` y no hace nada— y el único apaño que queda, arrastrar la miniatura en Mission Control,
suelta las ventanas de iTerm en pantalla completa. Así que `ccl` hace lo contrario: cambia al
escritorio destino *primero*, y la ventana nueva nace ahí. Sin arrastres y sin Mission Control.

Dos detalles que hubo que medir:

- **El cursor se mueve antes a la pantalla destino.** iTerm crea la ventana en el monitor donde
  está el ratón, no en el que tiene el Space activo — sin esto la ventana aparecía siempre en el
  monitor equivocado.
- **Crea una ventana, no una pestaña.** Una pestaña se suma a la ventana actual, que puede estar
  en otro escritorio.

El escritorio se **aprende usando `ccl`**: después de un salto con éxito la ventana está delante,
así que el Space activo es el de esa sesión. Se guarda por sessionId como *ordinal* (escritorio
1..N en el orden de `allScreens()`), porque los IDs de Space cambian entre reinicios.

Sin Hammerspoon no se rompe nada: la pestaña se abre donde caiga.

</details>

<details>
<summary><b>Sesiones dentro de tmux</b> — se encuentran, se enfocan y se reenganchan</summary>

Si lanzas Claude Code dentro de un panel de tmux, su TTY es de tmux y no de iTerm — así que `ccl`
la enseñaba con el ⚠ rojo, incapaz de encontrarla. Ahora las mapea:

- **Sesión enganchada** → `Enter` selecciona el panel dentro de tmux *y* enfoca la ventana de iTerm
  donde vive ese cliente de tmux. El puente es el TTY del cliente, que ese sí es de iTerm.
- **Sesión suelta** (se cayó iTerm y tmux siguió vivo) → `Enter` abre una pestaña nueva y hace
  `tmux attach`, con el panel correcto ya seleccionado.

Ese segundo caso es la razón de usar tmux: **las sesiones sobreviven al terminal**. Si iTerm se
cae no se pierde nada — una tecla las devuelve a la pantalla, todavía corriendo, en vez de tener
que reanudarlas desde disco.

Cuesta dos llamadas a `tmux` (~11 ms) por refresco, y nada en absoluto si tmux no está instalado o
no hay servidor levantado.

</details>

<details>
<summary><b>Cuando iTerm se cae</b> — recuperar las sesiones</summary>

Las sesiones de Claude Code mueren con su terminal. Así que cuando iTerm se va,
`claude agents --json` deja de verlas y `ccl` enseña un panel vacío **justo cuando más falta
hace** — medido en una caída real: 20 sesiones perdidas, y el registro devolviendo `[]` incluso
para los dos procesos que seguían vivos.

Pero la conversación está en disco, en `~/.claude/projects/`, y `claude --resume` la recupera.
`ccl --recent` lee esos transcripts y lista lo que se puede reanudar — repo, rama, modelo, tu nota
y el último prompt, para que puedas distinguirlas:

```
  RECUPERABLES (6)

[ 1] Verificar conexión USB del iPhone   movil-cari    hace 11h
     ✎ nuevo celu · develop · opus-5 · "…"
```

`Enter` abre una pestaña nueva de iTerm, entra en el directorio de la sesión y lanza
`claude --resume`. Una tecla por sesión. El resto del panel funciona igual: el filtro, la vista de
tabla y tus notas — que van por sessionId, así que sobreviven a que la sesión muera.

Dos cosas que conviene saber:

- **Funciona aunque `claude` no conteste.** Si el registro no responde, `ccl` asume que no hay
  nada corriendo y las lista todas. Fallar ahí sería fallar exactamente en el escenario para el
  que existe la función.
- **Las vivas se filtran con ese mismo registro**, así que si está desactualizado puede colarse
  una que sí está corriendo. Reanudarla abre una segunda pestaña sobre la misma conversación — el
  último prompt suele bastar para reconocer las que aún tienes abiertas.

Si prefieres no perderlas siquiera, lanza Claude Code dentro de tmux: las sesiones sobreviven al
terminal, y algún día `ccl` soportará tmux ([TODO.md](TODO.md)).

</details>

<details>
<summary><b>Reiniciar el terminal</b> — guardar las sesiones abiertas y devolverlas después</summary>

Antes de reiniciar iTerm o la Terminal, guarda lo que hay abierto:

```bash
ccl --save
# Guardadas 24 sesiones en 7 ventanas y 6 escritorios → ~/.claude/ccl-snapshot.json
```

Después del reinicio, devuélvelas:

```bash
ccl --restore --list   # mira el plan primero; no abre nada
ccl --restore
```

Cada ventana vuelve **con sus pestañas, en su orden, en el escritorio donde estaba**, y cada
pestaña ejecuta `claude --resume` en su directorio. Recorre los escritorios una sola vez y en orden.

Lo que cuida, porque es lo que duele:

- **Las que siguen corriendo se saltan.** Restaurar dos veces, o sin haber reiniciado nada, nunca
  abre la misma conversación dos veces.
- **Guardar sin nada abierto no hace nada.** El momento más probable para teclear `--save` por error
  es justo *después* del reinicio; no va a pisar la foto buena con una vacía. Además la anterior se
  conserva como `ccl-snapshot.json.prev`.
- **Cada sesión se reanuda con su cuenta** (`CLAUDE_CONFIG_DIR`), si usas más de una.
- Las que ya no tienen directorio se saltan y se listan.

El escritorio de cada ventana se lee al guardar, así que funciona también con sesiones a las que
nunca saltaste con `ccl` — para eso hace falta Hammerspoon. Sin él, las ventanas se abren donde
estés.

Para traerlas de una en una, `ccl --saved` abre el panel de siempre con las sesiones guardadas que
**aún no han vuelto** en gris, en un grupo POR VOLVER al final. `Enter` sobre una la reanuda en su
escritorio, y según vuelve cada una sale sola del gris. Solo aparece con ese comando: si no, cada
sesión que cierres a propósito después de un `--save` se quedaría en gris para siempre.

Dos límites: todo vuelve en **iTerm2**, también lo que estaba en Terminal.app, y **los paneles
divididos vuelven como pestañas**.

</details>

<details>
<summary><b>Tu propia nota en una sesión</b></summary>

`Ctrl-N` escribe una nota sobre la sesión seleccionada — un nombre que signifique algo para *ti*,
cuando `web-app` no dice lo suficiente:

```
[ 1] web-app-checkout-rework   web-app   hace 12m
     ✎ backend de facturación · main · opus-5 · "revisa el flujo de pago…"
```

`Enter` guarda, una nota vacía la borra, `esc` cancela. `Ctrl-N` arranca con el texto que ya
hubiera, así que corregir no es reescribir. **También se busca por ella al filtrar**, que es media
razón para escribirla: etiquetas como "facturación" un repo que se llama `web-app` y lo encuentras
por esa palabra.

Las notas son **por sesión**, con la del repo como respaldo: una sesión sin nota propia muestra la
de su directorio. Hacen falta las dos porque son dos usos distintos — *«esperando que Felipe haga
algo»* es el estado de UNA conversación, mientras que *«backend de facturación»* describe el repo y
vale para todas sus sesiones (y sobrevive a reiniciar Claude Code, que cambia el `sessionId`).

Se guarda en `~/.claude/ccl-notes.json`:

```json
{
  "por_sesion": { "<sessionId>": "esperando que Felipe haga algo" },
  "por_repo":   { "/Users/tu/code/api": "backend de facturación" }
}
```

`Ctrl-N` escribe la de la sesión; borrarla hace reaparecer la del repo. Las de repo se editan a
mano en ese archivo — es JSON plano a propósito. El formato anterior (un `{ruta: nota}` plano) se
sigue leyendo como notas de repo, así que nada de lo escrito antes se pierde.

No se purga nada: ni las sesiones muertas ni los directorios que ya no existen. Un disco externo
desmontado o un repo movido de sitio borraría en silencio algo que escribiste a mano, y el archivo
son unos pocos KB aunque acumule.

</details>

<details>
<summary><b>PAUSADAS: las que esperan a otro, no a ti</b></summary>

Una sesión parada porque espera la respuesta de un compañero, un despliegue o una revisión se ve
exactamente igual que una que te espera a *ti*: Claude Code solo dice `busy` o `idle`. Así que
`Ctrl-P` es **una marca tuya**.

Las pausadas van a su propio grupo, debajo de ESPERANDO, y —esto es lo que importa— **salen de la
cola de ESPERANDO**: `⌥1`…`⌥9` y `ccl -w` se las saltan, así que el atajo no puede mandarte justo
a la única que no puedes desatascar. `Ctrl-P` otra vez la devuelve.

Combínalo con una nota que diga *qué* estás esperando:

```
  PAUSADAS (2)

[ 4] api-invoice-rework        api       hace 2h
     ✎ esperando el esquema de Felipe · main · opus-5 · "…"
```

Si una pausada vuelve a trabajar aparece en TRABAJANDO, no aquí abajo: si está corriendo, no
espera a nadie. Ahí lleva un `⏸` azul delante del nombre, para que pausar una que aún trabaja se
note. Pero la marca solo se quita cuando **tú** le escribes. Una tarea de fondo que
termina o un mensaje de otra sesión de Claude también la ponen a trabajar —y son justo las
sesiones que pausas—, así que mientras eso corre sale en TRABAJANDO, y después vuelve aquí.

Se guarda junto a las notas, en `~/.claude/ccl-notes.json` bajo `pausadas`, como una lista de
sessionId, y cuándo pausaste cada una bajo `pausada_desde`. Tampoco se purga nada: un sessionId es un UUID y no vuelve, así que una entrada
huérfana no puede pausar a nadie por error.

</details>

<details>
<summary><b>Vista de tabla</b>, y qué columnas caen en una ventana estrecha</summary>

Todo lo que hace el panel sigue funcionando en la tabla: el cursor se queda en la misma sesión al
cambiar de vista, el clic elige la fila que pulsaste, y al filtrar se mantiene la cabecera de
columnas.

En una ventana estrecha desaparecen las columnas prescindibles (primero la de la IA, luego el
effort, el modelo, la rama, las esperas y al final el contexto) en vez de recortarlas todas hasta
hacerlas ilegibles; lo que sobra se lo queda la nota. Con `Ctrl-E` **escondes las columnas que no
miras** —estado, repo, rama, modelo, effort, ia, esperas, contexto, visto— y su sitio pasa a las
demás. Se recuerda, y `ccl --list --table` también lo respeta. Si escondes la de estado, la tabla
recupera las cabeceras de grupo, para que siga diciendo quién te espera; y las de la `ia`, el
`effort` y la `espera` solo ocupan sitio cuando alguna sesión tiene algo que poner en ellas. El
effort solo sale en amarillo con `xhigh` / `max`.

La columna `espera` cuenta las respuestas que una sesión espera **por Cliq o por correo**. Lee el
archivo de estado de `cliq-esperas`, `~/.local/state/cliq-esperas/estado.json` (o
`$CLIQ_ESPERAS_DIR`), y solo lo lee: sin archivo, no hay columna. Cuentan también las esperas
abiertas que ya recibieron una respuesta, porque el siguiente mensaje sigue llegándole a esa sesión.

El número no dice *de quién*, así que la fila lleva además `✉ Ana×2, Luis +3` detrás de la nota: en
cian quien aún no ha contestado, apagado quien ya lo hizo (la espera sigue abierta), `×2` si son dos
esperas con la misma persona y `+N` por las que no caben. El nombre sale abreviado a la primera
palabra. Se ve también cuando la ventana es demasiado estrecha para la columna `espera`, y esconder
esa columna con `Ctrl-E` esconde esto también. Si escribes un nombre en el filtro salen las sesiones
que esperan a esa persona.

`ccl --list --table` imprime lo mismo sin panel y sin colores, así que se puede pasar por una
tubería.

</details>

<details>
<summary><b>Contexto usado</b>: cuánto lleva cada sesión</summary>

Cada sesión muestra cuánto de su ventana de contexto lleva usado: `ctx 41%` en la línea de
detalle y una columna `ctx` en la tabla. Verde por debajo del 50 %, amarillo desde el 50 % y rojo
desde el 80 %. Es la cifra que tu statusline enseña dentro de cada sesión, pero de todas a la vez.

- **Los tokens** son los de la última respuesta de la sesión, sacados de su transcript: entrada
  más caché, la misma suma que usa Claude Code. Justo después de compactar es lo que dejó la
  compactación, no lo que había antes.
- **El tamaño de la ventana** sale del catálogo de modelos que Claude Code guarda en
  `~/.claude/cache/model-catalog/`: 1M para los modelos actuales, 200K para Haiku 4.5.

Un modelo que no está en ese catálogo —una sesión que va por otro proveedor, por ejemplo— enseña
en gris el número de tokens (`ctx 412K`): sin el tamaño de la ventana no hay porcentaje que dar.

Una compactación vuelve a inyectar tus archivos detrás, a veces cientos de KB, así que la última
respuesta puede quedar más allá de los 64 KB que lee `ccl` normalmente. Solo entonces busca más
atrás (hasta 2 MB), y solo una vez por cada cambio del transcript, no en cada refresco.

</details>

<details>
<summary><b>Qué modelo le conviene a cada sesión</b>, según Haiku</summary>

La tabla lleva una columna `ia` con la familia de modelo que Haiku recomienda para cada sesión,
juzgando por lo que hace de verdad: su nombre, su título y las herramientas y programas que ha usado
últimamente (ediciones, consultas a bases de datos, `ssh` y `git` cuentan como trabajo de código;
mensajes y consultas, como coordinación). `haiku` para leer y formatear, `sonnet` para coordinación,
análisis y cambios acotados, `opus` para código agéntico, revisiones, depuración y seguridad,
`fable` para trabajo autónomo de horas. Sale tenue si coincide con el modelo que usa la sesión; si
no, lleva una flecha: `↓sonnet` quiere decir que bastaría uno más barato, `↑opus` que le hace falta
uno mejor.

**Está apagada salvo que la enciendas**, porque gasta un poco de tu cuota de Claude y manda a la
API los títulos y prompts de tus sesiones. Arranca el panel con `CCL_IA=1`, o pon
`export CCL_IA=1` en tu `~/.zshrc`. Mientras no tenga nada que enseñar la columna no ocupa sitio,
y los modelos que fijes a mano (abajo) funcionan igual.

- **Solo pregunta cuando cambia el tema.** El panel lanza `claude -p --model haiku` en segundo
  plano cuando aparece una sesión o Claude Code le cambia el título: todas las pendientes en una
  sola llamada, y como mucho una llamada cada 30 s. Tarda unos 5 s y cuesta una fracción de
  céntimo.
- **No deja rastro**: ni transcript (así que nunca sale en `--recent`), ni carga tus hooks,
  settings o servidores MCP.
- **Se guarda** en `~/.claude/ccl-ia.json`, así que reabrir el panel no vuelve a preguntar.
  `ccl --list` y el atajo global solo leen eso; nunca llaman a nada.
- **Puedes fijarlo tú.** Añade `"a_mano": "sonnet"` (o `haiku`, `opus`, `fable`) a la entrada de
  esa sesión en `~/.claude/ccl-ia.json` —la encuentras por su `titulo`— o crea
  `"<sessionId>": {"a_mano": "sonnet"}`. Manda sobre Haiku sea cual sea el tema, ya no se pregunta
  por esa sesión, y no caduca. Borra la clave para devolvérsela a Haiku.
- Lo que le llega a Haiku es el nombre, el título y el último prompt de cada sesión (recortado),
  y cuántas veces usó cada herramienta y cada programa: solo los nombres, nunca sus argumentos
  ni su salida.

</details>

<details>
<summary><b>Por proyecto</b>, y qué cuenta como uno</summary>

La columna `repo` es solo el nombre del directorio de la sesión, y para agrupar no sirve de mucho:
una sesión en `api/apps/web` dice `web`, y una en un worktree dice el nombre del worktree. Así que
un **proyecto** es el repositorio al que pertenece el directorio:

- Las subcarpetas van con su repo: sube hasta encontrar `.git` o `.svn`.
- **Los worktrees van con su repo principal**, vivan donde vivan — el archivo `.git` de un
  worktree vinculado apunta a él. Incluso los worktrees que ya borraste, que es de lo que está
  lleno `ccl --recent`.
- Un submódulo, o un checkout de SVN anidado, es un proyecto propio.
- Nunca sube hasta tu directorio personal, así que unos dotfiles en `~/.git` no se tragan todas
  las sesiones que no tienen repo propio. Un directorio sin repositorio es su propio proyecto.

No se ejecuta `git` para nada de esto: lee un puñado de archivos, unos milisegundos para cientos
de directorios.

Los proyectos van en **orden alfabético**, para que no cambien de sitio según las sesiones se
ocupan o se quedan esperando — hasta que les das tu propio orden: **arrastra una pestaña** sobre
otra, o mueve la actual con `Shift-←` `Shift-→`. El orden se guarda, y los grupos de *Todas* y
`ccl --list --projects` lo siguen; un proyecto que no has colocado va detrás de los que sí, en
orden alfabético. Dentro de cada uno, el orden de siempre: primero lo que trabaja, luego lo que te
espera. Cada fila dice su estado, y la columna `repo` solo enseña algo cuando la sesión no está en
la raíz — el worktree o la subcarpeta donde está.

Las **pestañas** (`←` `→`, dando la vuelta, o un clic) enseñan un proyecto cada vez, agrupado por
estado. La barra se desplaza cuando no cabe, siempre con la actual a la vista, y `‹` `›` avisan de
que hay más — un clic en ellas trae la siguiente oculta de ese lado. El filtro funciona dentro de
una pestaña, y si se cierran todas las sesiones del proyecto en el que estás, vuelve a *Todas*.

`⌥1`…`⌥9` y `ccl -w` no cambian: siguen contando sobre la cola entera de ESPERANDO, estés en la
vista o la pestaña que estés — la misma tecla no puede llevarte a sesiones distintas según cómo
esté agrupada la lista. Teclear un número sigue funcionando para una sesión de otra pestaña.

`ccl --list --projects` (con o sin `--table`) imprime la lista agrupada sin panel.

</details>

<details>
<summary><b>Ratón, y cómo seleccionar texto para copiar</b></summary>

Clic selecciona, **doble clic abre**, la rueda mueve la selección; en la vista por proyecto, un
clic en una pestaña cambia a ella, y arrastrarla la mueve. El doble clic no lo reporta el terminal
— solo llegan clics sueltos — así que se sintetiza midiendo el tiempo entre dos clics en la misma
fila (400 ms).

Mientras el panel está abierto **los clics son suyos**, así que arrastrar no selecciona texto.
Tres vías, de la más rápida a la más cómoda:

| Cómo | Cuándo |
|---|---|
| `⌥` + arrastrar, luego `⌘C` | Copiar algo suelto sin salir del panel |
| `CCL_MOUSE=0 ccl` | Vas a copiar mucho: arranca sin ratón y la selección es la normal |
| `ccl --list` | Lo más cómodo: sin panel, y queda en pantalla. `ccl --list \| pbcopy` copia todo |

`⌥` funciona porque iTerm2 no le pasa el evento al programa cuando ese modificador está pulsado.
Y ojo con el panel: usa la pantalla alternativa, así que **al salir se restaura lo que había y se
lleva la lista** — si quieres copiar de ahí, hazlo antes de salir. Por eso `--list` suele ser
mejor idea: escribe en la pantalla normal y se queda en el scrollback.

Como `--list` detecta que no escribe a un terminal, la salida por tubería va **sin códigos de
color**, lista para pegar.

</details>

<details>
<summary><b>Filtrar</b></summary>

Con muchas sesiones, escribe para reducir la lista: `supp` deja solo las de `support-agent`.
También cuenta el proyecto: `api` encuentra las sesiones de sus worktrees y subcarpetas.
Ignora mayúsculas y acentos (`migracion` encuentra `migración`), y varios términos se combinan
sin importar el orden: `api backend` casa igual que `backend api`.

Mientras filtras, los dígitos forman parte del texto (para buscar `v5` o `0042`); con el filtro
vacío vuelven a ser selección de número.

En ventanas pequeñas la cabecera del grupo queda **fija arriba** al hacer scroll, para que no
pierdas de vista si estás en TRABAJANDO o en ESPERANDO.

</details>

<details>
<summary><b>Varias cuentas de Claude Code</b></summary>

Detecta sola `~/.claude` y cualquier `~/.claude-<algo>` que tenga un `projects/` dentro, así que
las sesiones de una segunda cuenta aparecen sin configurar nada. Cuando hay más de una, se añade
una columna con el nombre de la cuenta.

Para fijar la lista a mano:

```bash
export CCL_CONFIG_DIRS=~/.claude:~/.claude-trabajo
```

</details>

<details>
<summary><b>Numeración estable y colores</b></summary>

El número de cada sesión se guarda en `~/.claude/ccl-numbers.json` y **no cambia entre
ejecuciones**, aunque la lista se reordene por actividad. Puedes memorizar "el 7 es el backend".
Cuando una sesión muere, su número se libera y se recicla.

| Elemento | Significado |
|---|---|
| Nota `✎` | salmón apagado en negrita — es lo único de esa línea que escribiste tú |
| Antigüedad | verde reciente → amarillo → gris viejo |
| Modelo | azul Opus · verde Sonnet · gris Haiku · magenta Fable |
| `effort` | amarillo solo en `xhigh` / `max` |
| `espera` | cuenta en cian de las respuestas que la sesión espera por Cliq o correo; vacía si ninguna |
| `✉ Ana×2, Luis +3` | de quién espera: cian aún no ha contestado, apagado ya lo hizo; `×2` dos esperas, `+3` tres más |
| ⚠ rojo | La sesión no está en una ventana de iTerm |
| `⚡2` | Esa sesión tiene 2 comandos de Bash corriendo ahora mismo |
| nombre en rojo, `misma conversación que [26]` | La misma conversación está abierta en dos procesos (un `claude --resume` mientras seguía abierta); las dos escriben en el mismo transcript, así que cierra una |
| fila seleccionada | barra `▌` cian y una banda gris oscura en toda la fila; el texto gris se aclara encima para que se siga leyendo |

La banda es un fondo de la paleta de 256, que se lee bien en un tema oscuro y mal en uno claro.
`CCL_CURSOR_BG=236 ccl` cambia el color (un índice de xterm-256) y `CCL_CURSOR_BG=0 ccl` lo apaga
— la barra `▌` se queda en los dos casos, así que la selección nunca queda en duda.

</details>

<details>
<summary><b>Cómo funciona</b>, y dos trampas de rendimiento</summary>

1. **Origen de datos**: `claude agents --cwd ~ --json` da PID, cwd, nombre y estado de cada
   sesión viva.
2. **PID → ventana de iTerm**: `ps -o tty=` da el TTY de cada proceso, y un AppleScript devuelve
   el par ventana/pestaña de iTerm2 para cada TTY.
3. **Contexto de cada sesión**: se leen **solo los últimos 64 KB** del transcript
   (`~/.claude/projects/*/<sessionId>.jsonl`) para sacar la última actividad, la rama, el modelo,
   el effort, el contexto usado y el último prompt. Es imprescindible: esos archivos llegan a superar los 100 MB y
   leerlos enteros haría el comando inusable.
4. **Refresco**: en un hilo aparte, cada 4 s mientras interactúas, relajándose a 20 s tras dos
   minutos sin teclear. En reposo el panel consume 0 % de CPU.

Un par de detalles que costaron encontrar:

- El AppleScript **no** recorre sesión por sesión. Resolver la ruta completa
  (`tty of session s of tab t of window w`) cuesta una llamada IPC por propiedad y tardaba 2,2 s
  con 44 pestañas. Con dos consultas masivas y reconstrucción en Python baja a ~0,5 s.
- **El `mtime` del transcript no sirve** como "última actividad": se escribe en bloque y varias
  sesiones acaban con la misma marca. Hay que usar el último campo `timestamp` de dentro del
  archivo.

</details>

## Tests

```bash
python3 test_ccl.py         # lógica pura — rápido (~2 s)
python3 test_panel.py       # el panel de verdad, sobre un pty (~3 min)
```

Sin dependencias, y **ninguno de los dos toca iTerm ni lanza `claude`**.

`test_ccl.py` cubre la lógica pura: helpers de ancho, numeración estable, parseo de la salida de
AppleScript, lectura de transcripts, agrupación y orden (por estado y por proyecto), la detección de proyectos y la barra de
pestañas, la pausa, el filtro, multi-cuenta, las
columnas de las dos vistas, el listado estático, la pantalla de ayuda, la decodificación de
teclas y ratón, y el manejo de errores.

`test_panel.py` arranca **el panel entero en un pty** y comprueba lo que solo se ve corriéndolo:
que las flechas y la rueda muevan el cursor donde deben, que un clic caiga en la fila correcta en
las dos vistas, que el doble clic abra y dos clics lentos no, que el editor de notas se quede el
teclado —un `Ctrl-P` en medio de la frase no puede pausar nada a tus espaldas—, que la ayuda
pagine y que `--list` salga sin colores. Es hermético porque sustituye la lista de sesiones por datos sintéticos y deja el mapa de
iTerm vacío: **el salto falla con elegancia y no le roba el foco a nadie**.

Uno de ellos es un guardarraíl de diseño: comprueba que **ninguna acción cuelgue de una letra
suelta**, porque cualquier letra empieza a filtrar. Ya pasó dos veces (`r` impedía buscar
"revisa").

El CI corre las dos suites en Linux (Python 3.9/3.11/3.13) y en macOS, donde además comprueba que
el script degrada con un error claro cuando Claude Code no está instalado.

<details>
<summary>Regenerar el demo</summary>

```bash
python3 make_demo.py            # la animación de arriba
python3 make_demo.py --table    # la imagen fija de la vista de tabla
```

Graba el programa de verdad en un pty con sesiones sintéticas y escribe `demo.svg` / `table.svg`.
Sin dependencias, sin paso de grabación manual, y no expone ninguno de tus repos ni prompts reales.

</details>

## Limitaciones conocidas

- **Formato interno no documentado**: `aiTitle` y `lastPrompt` vienen del transcript de Claude
  Code, que Anthropic no documenta y puede cambiar en cualquier versión. Se tratan como
  opcionales — si desaparecen, el panel sigue funcionando sin esa información.
- **Las sesiones aparcadas salen como BACKGROUND.** Claude Code puede aparcar una sesión: la
  conversación sigue en un job de fondo, con otro id, y su pestaña de iTerm se queda con el
  proceso original — que desaparece de `claude agents`. `ccl` une los dos a través de
  `~/.claude/sessions/` (tampoco documentado): la fila es el job, así que dice BACKGROUND, pero
  `Enter` te lleva a la pestaña, y la conversación de la pestaña no se ofrece para reanudar como
  si hubiera muerto. Si ese formato cambia, la fila simplemente deja de llevar a la pestaña.
- **Solo iTerm2** para el salto de ventana. El listado funciona en cualquier terminal.
  Terminal.app sí sería viable (expone `tty` por AppleScript) y tmux también; ver
  [TODO.md](TODO.md).
- **Solo macOS y Linux/WSL.** En Windows nativo (sin WSL) el script ni arranca: el panel usa
  `termios`/`tty`, que no existen ahí. Portarlo es un trabajo real, no un ajuste — está desglosado
  en [TODO.md](TODO.md).
- **En Linux/WSL el salto solo llega a sesiones de tmux.** Con Windows Terminal, `ccl` renombra la
  pestaña del destino a `ccl:<sesión de tmux>` (una opción de la sesión de tmux, no tu configuración
  global), busca una pestaña con ese título por UI Automation de Windows (`powershell.exe`) y la
  selecciona; si no hay, abre una pestaña nueva con `tmux attach`. Cuesta unas décimas de segundo, y
  el título es lo único que une una sesión con su pestaña: una pestaña que renombras a mano deja de
  encontrarse (y `ccl` abre otra). Saltar a la sesión donde corre el propio `ccl` es un
  `switch-client` a secas. Sin `wt.exe` (Linux normal, o WSL sin Windows Terminal) una sesión
  enganchada en *otro* terminal no se puede traer al frente: `ccl` cambia tu propio cliente a ella
  cuando corre dentro de tmux (nunca anidada), o imprime el `tmux attach -t …` que hay que ejecutar.
- **`--restore` no está disponible en Linux/WSL**: devuelve cada sesión a su ventana, su pestaña y
  su escritorio, y eso solo tiene sentido en macOS. Usa `ccl --recent`, que reabre cada sesión en
  una ventana nueva de tmux (o imprime la orden a ejecutar si estás fuera de tmux).
- **Las teclas en Linux/WSL dependen de tu terminal.** En Windows Terminal, `Alt-1…9` llegan como
  `Ctrl-A…Ctrl-I` (medido con `cat -v`), así que `ccl` no distingue `Alt-3` de `Ctrl-C` — y sale.
  El sustituto de `Alt-N` es `ccl -w <n>` (la `n`-ésima sesión de la cola ESPERANDO, que es lo que
  también cuenta `Alt-N`). Para recuperar el `Alt-N` de verdad sin tocar `Ctrl-C`, puedes decirle a
  Windows Terminal que mande `ESC` + el dígito, que `ccl` ya lee como `Alt-N`: en su `settings.json`,
  dentro de `"actions"`, añade una entrada por dígito —
  `{ "command": { "action": "sendInput", "input": "\u001b3" }, "keys": "alt+3" }` para `Alt-3`.
  *(Es una sugerencia, aún sin medir: compruébalo con `cat -v` antes de fiarte.)*
  En la terminal integrada de VS Code,
  `Ctrl-G`, `Ctrl-P` y `Ctrl-E` los toma VS Code antes de que `ccl` los vea (el ajuste
  `terminal.integrated.sendKeybindingsToShell` se los entrega). Flechas, `Enter`, `Esc`, `Tab`,
  `Ctrl-T/N/G/P/E` y el ratón funcionan en Windows Terminal.

## Qué falta

Terminal.app, Windows nativo, otras terminales y algunos detalles menores, con lo ya investigado
de cada uno: [TODO.md](TODO.md) (en inglés, como el resto de lo que mira quien vaya a contribuir).

## Licencia

MIT — ver [LICENSE](LICENSE).
