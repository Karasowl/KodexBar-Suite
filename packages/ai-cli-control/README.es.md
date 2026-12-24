# ai-cli-control

Documentación en español. La documentación completa en inglés está en [README.md](README.md).

`ai-cli-control` es un selector local para iniciar Codex, Claude, Grok, Antigravity, OpenCode, Cursor, Hermes, Devin, Copilot o Qwen desde el directorio actual de la terminal. Conserva el directorio de trabajo y el entorno de la CLI elegida. Es trabajo original y no es un fork de KodexBar.

Este paquete también se mantiene dentro del [monorepo KodexBar Suite](../../README.es.md). Desde la raíz de ese repositorio, usa `./install.sh` para instalarlo junto con el widget de Plasma. El `install.sh` del paquete sigue disponible para uso independiente.

## Funciones

- Selecciona proveedor, modelo, esfuerzo de razonamiento y modo de permisos.
- Usa KDialog cuando está disponible, Yad como respaldo gráfico y un selector interactivo de terminal como último respaldo.
- Lee los modelos de Codex desde la caché local y consulta los catálogos de Grok y Antigravity al seleccionarlos.
- Ejecuta una o varias actualizaciones de CLI en orden fijo y continúa después de un fallo.
- Recupera historiales locales de conversación de Codex, Claude, Grok y Antigravity en modo de solo lectura con `ai recover`.
- Muestra comandos de inicio y actualización con `--dry-run`.
- Usa inglés de forma predeterminada. Los entornos en español reciben texto en español. `--language en` y `--language es` sustituyen la detección de locale.
- Conserva cada comando de inicio y actualización como arreglo de argumentos sin evaluación de shell.
- Incluye `kodexbar-quotas`, un motor local de cuotas para el widget KodexBar Suite, `kodexbar-panel`, un adaptador compacto para barras no KDE, y `kodexbar-tray`, un indicador StatusNotifierItem.
- Incluye `kodexbar-skills`, un inventario local de skills para Codex, Claude, Grok, Gemini CLI, OpenCode y Hermes. El widget lo muestra en modo de solo lectura.

## Requisitos

- Python 3.10 o posterior.
- Al menos una CLI de proveedor compatible en `PATH` cuando se vaya a iniciar.
- `kdialog` o `yad` opcionales para selección gráfica.
- Una caché legible de modelos Codex en `~/.codex/models_cache.json` al seleccionar Codex.

Antigravity debe estar disponible como `agy` y autenticado antes de consultar su catálogo. Este proyecto no instala, elimina, autentica ni configura ninguna CLI de proveedor.

## Inicio rápido

Ejecuta desde un clon o una versión extraída:

```bash
./ai
./ai --text
./ai --dry-run
./ai --language es --text
./ai --version
```

El selector gráfico usa primero KDialog y después Yad. Sin sesión gráfica usa el selector de texto. Cancelar cualquier paso termina correctamente y no inicia una CLI.

El selector de texto acepta opciones numeradas. Para la lista de actualizaciones acepta números separados por comas, `all` o `0` para cancelar.

## Recuperar conversaciones

`ai recover` es un motor independiente y de solo lectura para transportar una conversación local previa al contexto actual. Lee los historiales de los proveedores sin modificarlos. Funciona desde el clon o después de instalarlo:

```bash
./ai recover claude
ai recover claude last
ai recover codex 3 --save
ai recover grok ID_DE_SESION --stdout --max-chars 800
```

Usa primero la recuperación posicional:

- `ai recover PROVEEDOR` lista las sesiones del proyecto actual, de más reciente a más antigua, con índices estables desde 1.
- `ai recover PROVEEDOR last`, un índice o un id de sesión recupera esa conversación. En una terminal ofrece copiar, guardar Markdown o mostrar el dump. `--copy`, `--save [RUTA]` y `--stdout` eligen el destino directamente.
- En un pipe o redirección siempre imprime el dump normalizado sin menú, para que la automatización siga siendo segura. `--cwd` y `--max-chars` funcionan también con esta forma.

La interfaz avanzada para máquinas se conserva: `ai recover list --provider PROVEEDOR` y `ai recover dump --provider PROVEEDOR --id last`. Los proveedores son `codex`, `claude`, `grok`, `agy` y `antigravity` como alias de `agy`. Para Claude, `last` omite la sesión que parece activa y toma la sesión pasada más reciente. Los dumps muestran `[TRUNCADO: ...]` cuando la salida fue recortada.

Cuando existe el directorio de configuración de la CLI correspondiente, la instalación agrega adaptadores delgados `recover-chat` para Claude en `~/.claude/skills/recover-chat/` y Grok en `~/.grok/skills/recover-chat/`. El adaptador de Claude usa su herramienta de preguntas interactivas para seleccionar y el de Grok presenta una lista numerada en el chat. Los usuarios de Codex y Antigravity invocan `ai recover` directamente, porque no hay un mecanismo de adaptadores de usuario verificado para ellos.

## Inicio no interactivo

Los argumentos ocultos de automatización se admiten para scripts y pruebas reproducibles:

```bash
./ai --dry-run --provider codex --model gpt-5 --effort high --permissions ask
./ai --dry-run --provider claude --model opus --effort high --permissions accept-edits
./ai --dry-run --provider grok --model grok-4 --effort medium --permissions default
./ai --dry-run --provider antigravity --model 'Gemini 3.1 Pro (High)' --effort included --permissions plan
```

Los nombres de modelo de Antigravity ya incluyen su nivel. El flujo interactivo no pide esfuerzo para Antigravity y `--effort included` no agrega una bandera de esfuerzo.

## Permisos y argumentos de inicio

El selector construye comandos como arreglos de argumentos. Estas asignaciones se pasan exactamente a la CLI del proveedor:

| Proveedor | ID de permiso | Argumentos |
| --- | --- | --- |
| Codex | `read-only` | `--sandbox read-only --ask-for-approval never` |
| Codex | `ask` | `--sandbox workspace-write --ask-for-approval on-request` |
| Codex | `automatic` | `--sandbox workspace-write --ask-for-approval never` |
| Codex | `full` | `--dangerously-bypass-approvals-and-sandbox` |
| Claude y Grok | `plan`, `manual` o `default`, `accept-edits`, `auto`, `dont-ask`, `bypass` | `--permission-mode` con el valor del proveedor |
| Antigravity | `manual` | Sin argumento de permiso |
| Antigravity | `plan` | `--mode plan` |
| Antigravity | `accept-edits` | `--mode accept-edits` |
| Antigravity | `sandbox` | `--sandbox` |
| Antigravity | `full` | `--dangerously-skip-permissions` |

La disponibilidad del proveedor, el entitlement del modelo y el comportamiento de cada proveedor siguen bajo control de ese proveedor.

## Actualizar CLIs de proveedor

Elige **Actualizar CLIs** en el selector principal o usa una lista no interactiva:

```bash
./ai --update codex,grok
./ai --update all --dry-run
```

Los identificadores válidos son `codex`, `claude`, `grok` y `antigravity`. Las actualizaciones siempre se ejecutan en ese orden aunque el orden de entrada sea distinto. Los arreglos exactos de actualización son `codex update`, `claude update`, `grok update` y `agy update`.

Antes y después de cada actualización real, el selector intenta ejecutar `<cli> --version`. La salida estándar y de error de cada actualización permanece conectada a la terminal. Una CLI ausente o fallida se reporta y las CLIs restantes continúan. El estado final es `0` solo si todas las actualizaciones seleccionadas tienen éxito. `--dry-run` imprime los arreglos de actualización sin consultar versiones ni ejecutar actualizaciones.

## Instalación y eliminación

La instalación copia el ejecutable a una ubicación duradera de propiedad del usuario. Nunca deja `~/.local/bin/ai` apuntando al clon o directorio de la versión.

```bash
./install.sh
ai --version
./uninstall.sh
# Si el clon ya no existe:
~/.local/share/ai-cli-control/uninstall.sh
```

El ejecutable instalado queda en `~/.local/share/ai-cli-control/ai` y `~/.local/bin/ai` es su enlace simbólico. El motor independiente `recover.py`, `kodexbar-quotas`, `kodexbar-panel`, `kodexbar-tray`, sus iconos y una copia de `uninstall.sh` quedan junto al ejecutable para eliminarlos después de borrar el clon. No usa `sudo`. La instalación no sustituye un comando local existente que no pertenezca al proyecto. Solo instala adaptadores si existe el directorio de su CLI y nunca reemplaza un skill `recover-chat` ajeno. La eliminación verifica los marcadores de propiedad y borra solo archivos del proyecto. Ambos scripts son idempotentes.

## Monitor de modelos locales (estacionado)

`local-ai` es la única interfaz que usa el widget de Plasma para los modelos locales. Devuelve JSON normalizado, así que el widget no interpreta procesos ni salidas específicas de cada runtime. Descubre solo raíces configuradas y directorios convencionales que existan. No recorre todo el home ni el disco.

```bash
local-ai status
local-ai unmount llama_cpp ID_DEL_MODELO
local-ai release comfyui
```

El esquema de estado informa tipo de modelo, confianza y evidencia de clasificación, estado instalado o montado, actividad, rendimiento atribuible y memoria cuando el runtime la reporta. `tok/s` solo aparece cuando el runtime entrega tokens reales. Otros motores pueden no aportar tasa, aportar una tasa propia de medios o solo actividad y memoria. El observador opcional de GPU usa `nvidia-smi` y `/proc` solo como evidencia de lectura. Un proceso GPU no reconocido aparece como `unknown_process`, sin tasa ni capacidades de control. Si faltan permisos o las herramientas de NVIDIA, simplemente no se muestra esa observación.

La descarga individual existe solo cuando el runtime la expone. ComfyUI muestra **Liberar motor**, que llama a su API de liberación de memoria y deja claro que afecta al motor, sin fingir una descarga por modelo. Las acciones rechazan solicitudes activas. Detener requiere `--confirm`, vuelve a comprobar la actividad propia del runtime, incluida la cola de ComfyUI, y solo apunta a un servicio `systemd` de usuario configurado y cargado. Nunca se termina un proceso desconocido.

Los adaptadores incluidos se instalan con el paquete. Los adicionales son descriptores JSON declarativos. El contrato está en [`local_ai_drivers/CONTRACT.md`](local_ai_drivers/CONTRACT.md). Nunca se carga Python desde un directorio de configuración de usuario.

Usa `examples/local-ai.json` como plantilla portable de configuración. `examples/` incluye también plantillas opcionales para router llama.cpp y OpenCode. No se instalan, y este cambio no descarga modelos ni instala OpenCode.

Ejecuta `local-ai opencode-catalog` para imprimir el catálogo actual de llama.cpp como bloque de proveedor OpenCode con `@ai-sdk/openai-compatible`. Revísalo e intégralo manualmente. El comando nunca escribe ni reemplaza una configuración existente de OpenCode.

## Inventario y sincronización de skills

`kodexbar-skills status` inspecciona los directorios convencionales de seis proveedores y devuelve un inventario JSON. No recorre todo el home. El estado distingue enlaces a una fuente común, copias independientes idénticas, proveedores sin la skill y contenido divergente. Los conflictos aparecen primero. Cada skill se limita a 4096 archivos o 128 MiB durante el fingerprint para mantener acotado el refresco. Cada fuente compartida se lee una sola vez por inventario, aunque varios proveedores apunten a ella. Los árboles ilegibles y los enlaces circulares se muestran como conflictos.

```bash
kodexbar-skills status
kodexbar-skills sync --skill NOMBRE --source codex
kodexbar-skills sync --skill NOMBRE --source codex --targets gemini,opencode --apply
kodexbar-skills batch --changes-json '[{"skill":"NOMBRE","provider":"gemini","enabled":true}]'
kodexbar-skills batch --changes-json '[{"skill":"NOMBRE","provider":"gemini","enabled":true}]' --apply
```

`sync` y `batch` son simulaciones salvo que se añada `--apply`. `batch` recibe una lista explícita de celdas y su estado deseado. Activar enlaza una ausencia o respalda y enlaza una copia idéntica. Desactivar retira únicamente un enlace que todavía apunta a la fuente compartida. No borra fuentes, copias regulares ni contenido divergente.

El preflight valida todos los destinos del lote y vuelve a medir cada fuente antes de escribir. Una copia normal con el mismo contenido se mueve primero a `.<nombre>.backup-<fecha>`. Un enlace hacia otra fuente, una copia divergente o un cambio posterior a la vista previa cancela el lote completo. Si una escritura falla, intenta revertir todos los enlaces y restaurar los respaldos ya creados.

Las raíces admitidas son `~/.codex/skills`, `~/.claude/skills`, `~/.grok/skills`, `~/.gemini/skills`, `~/.config/opencode/skills` y `~/.hermes/skills`. Los directorios ocultos se omiten. Los nombres no portables aparecen en el inventario, pero nunca son candidatos de sincronización.

## Motor de cuotas

`kodexbar-quotas` es el comando local predeterminado del widget. Lee los proveedores habilitados desde `~/.config/codexbar/config.json`. Claude, Codex, Grok, Cursor, Hermes y Devin se consultan de forma nativa con HTTP de la biblioteca estándar:

- Claude: JSON OAuth en `https://api.anthropic.com/api/oauth/usage` (límite de 15 segundos). Cuando el access token guardado falta, está por vencer o Anthropic lo rechaza con HTTP 401, el motor primero deja que Claude Code lo renueve con `claude -p /cost` (no llama a ningún modelo y se hace como máximo una vez cada diez minutos). Si eso no basta, intercambia el refresh token en el endpoint del vendor y guarda el resultado en `~/.claude/.credentials.json`. Solo un refresh token muerto pide correr `claude` para iniciar sesión.
- Codex: uso OAuth del backend de ChatGPT (`/wham/usage` o `/api/codex/usage`) con `~/.codex/auth.json`. Sin renovación automática del token. Si falla la autenticación, se pide ejecutar `codex` para iniciar sesión.
- Grok: facturación gRPC-web sin cookies en el endpoint de créditos de Grok con `~/.grok/auth.json`. Si el bearer falta, está por vencer o Grok lo rechaza con HTTP 401, el motor cambia el `refresh_token` en el endpoint de xAI y guarda el bearer nuevo. Un fallo de red sigue siendo reintentable. Solo un refresh token muerto pide ejecutar `grok login`.
- Hermes: créditos restantes de Nous Portal en `/api/oauth/account` con el access token de `~/.hermes/auth.json`. No gasta el refresh token. Si falla la autenticación, se pide ejecutar `hermes model`.
- Devin: porcentajes restantes de SeatManagement con el `windsurf_api_key` de `~/.local/share/devin/credentials.toml`. Sin renovar tokens. Si falla la autenticación, se pide ejecutar `devin auth login`.

OpenCode Go, Antigravity y cualquier proveedor desconocido siguen usando `codexbar` upstream por proveedor. Codex y Grok solo pueden caer a ese compañero ante fallos de red o infraestructura reintentables, nunca ante errores de autenticación. Los errores conservan su causa exacta y una categoría estructurada de reintento. El HTTP 429 de Claude se conserva como error de proveedor no reintentable para que el widget mantenga la lectura en caché. El motor no vuelve a consultar el endpoint de uso de Claude hasta que pasa la espera que indica `Retry-After`, cinco minutos si falta ese encabezado y como máximo seis horas.

Cuando el endpoint de uso no da lectura para una cuenta de Claude, porque está limitado y no hay nada guardado o porque contesta HTTP 403 (por ejemplo `oauth_not_allowed_for_organization`), el motor lee el uso que Claude Desktop registra en `plan-usage-history.json` dentro de `~/.config/Claude*/`. Solo cuentan las muestras cuyo `org` es exactamente el `oauthAccount.organizationUuid` del `.claude.json` de esa cuenta. Ese archivo es `<configDir>/.claude.json` para un perfil con carpeta propia y `~/.claude.json` para el perfil por defecto. Sin una coincidencia exacta no hay respaldo, así que una cuenta nunca muestra los números de otra. La muestra más reciente de esa organización solo se usa si tiene como máximo una hora. Desktop escribe una cada 15 minutos mientras está abierto, así que una muestra más vieja significa que Desktop está cerrado. La entrada lleva entonces `source: "claude-desktop"`, la hora de la muestra en `usage.updatedAt`, el porcentaje semanal en `usage.secondary` y el de cinco horas en `usage.primary` solo cuando la muestra lo trae. Desktop no registra horas de reinicio. `fallback.reason` conserva el error original, y el popup del widget lo muestra para explicar por qué no hay lectura directa. Los fallos de inicio de sesión, de red o de formato nunca usan este respaldo. Solo funciona en Linux, porque la ubicación del archivo en Windows todavía no está verificada.

Las lecturas upstream nunca abren el navegador. El CLI de un proveedor que no puede renovar su sesión puede intentar iniciarla en el navegador. `agy` lo hace cuando no hay internet, y el widget pregunta cada minuto. El motor ejecuta cada lectura upstream, y también la renovación de Claude Code en segundo plano, con todos los abridores de navegador apuntando a un sustituto que solo registra el intento. Si una lectura pide el navegador y no termina en tres segundos, se detiene junto con todos los procesos que inició, y su proveedor informa un error `authentication`, así que el widget ofrece volver a iniciar sesión en vez de abrir una pestaña en cada actualización. Una lectura upstream que agota su tiempo también detiene todos los procesos que inició.

El comando exacto `cost --format json --json-only` conserva el payload completo de upstream como ancla de 6 horas en `~/.cache/kodexbar-suite/cost.json`. Su refresco de 15 minutos lee solo los bytes añadidos en `~/.codex/sessions/**/*.jsonl` y `~/.claude/projects/**/*.jsonl`, con offsets y agregados por archivo en `cost-incremental.json`. Las tarifas por modelo se ajustan desde el ancla, no se codifican en este proyecto. Los modelos desconocidos aportan tokens sin costo. Un estado incremental dañado o un resultado inconsistente sirven el ancla sin cambios. Cuando el ancla cumple 6 horas, se devuelve de inmediato mientras un único scan contenido y de baja prioridad la reemplaza en segundo plano. Las demás variantes de argumentos de `cost` se reenvían a upstream. Si upstream no está instalado, el comando exacto devuelve `[]`.

Los perfiles nativos de Claude guardan sus cuotas y tiempos de espera entre consultas en su propio directorio de credenciales. Las fuentes de credenciales explícitas y los perfiles secundarios nunca recurren a la cuenta ambiental de upstream. La renovación de credenciales y los cambios de perfiles usan bloqueos entre procesos en Linux y Windows. Las redirecciones HTTP nativas se limitan al origen inicial para evitar reenviar credenciales a otro servidor.

Las invocaciones de uso con banderas que el motor no implementa, como `--status`, se delegan por completo a `codexbar` upstream. `kodexbar-quotas --help` y `--version` los responde el propio motor y no necesitan ningún otro programa. `--all-accounts` se resuelve de forma nativa para las fuentes nativas de Grok y Cursor. Los demás proveedores y fuentes conservan todos los argumentos al delegar.

El instalador lo coloca en `~/.local/share/ai-cli-control/kodexbar-quotas` y enlaza `~/.local/bin/kodexbar-quotas` solo cuando ese enlace pertenece a este paquete.

Grok lee el tipo y las fechas de `config.current_period`. Las fechas deprecated se usan solo cuando falta `current_period`. El cero predeterminado exige una configuración de cuota válida. Los ID y nombres de producto se conservan dentro de una sola barra de composición, incluidos Cursor, Grok Chat, Grok Bot y Bugbot. El motor expone `prepaidBalance` en centavos y `credits.remaining` positivo en USD, separado de la cuota incluida. El modo de autenticación no identifica el nivel del plan.

Cursor conserva sus endpoints nativos de uso y plan. Los planes fusionados muestran un solo total semanal de `The X Subscription` en `usage.secondary`, con el reinicio de cuota en vez de la renovación del plan. Los planes legacy confirmados conservan los presupuestos mensuales Cursor Models y Other Models. La modalidad del plan exige un estado gRPC de éxito explícito. Si falla la consulta del plan, se conserva la medición válida con `periodType: unknown`, sin inventar presupuestos mensuales.

### Cuentas Grok separadas y cuota compartida verificada

`usage.sharedQuota` solo se emite para un plan unificado con usuario xAI y equipo de facturación verificados por el servidor. Grok usa `AuthManagement/GetUser`. Cursor usa `GetMe`, `GetSandMarketingIdentity` y la vista individual disponible de `GetIndividualUnificationPrepaidPreview`. Si falta la prueba de identidad, se conserva la cuota sin clave compartida. Los ID se publican como hashes. El correo, el porcentaje y el reinicio nunca prueban la vinculación. Los planes de equipo Cursor siguen separados hasta poder verificar su ámbito de facturación.

Grok admite la fuente de perfil existente `grok-auth` y el alta de cuentas administradas. Para conservar la cuenta habitual y preparar otra:

```sh
kodexbar-quotas profiles add --provider grok --label "The X Subscription"
kodexbar-quotas profiles login --provider grok --id the-x-subscription
kodexbar-quotas usage --provider grok --json --all-accounts
```

El primer comando solo añade el perfil y una carpeta de credenciales vacía. El segundo inicia un login interactivo explícito con el `GROK_HOME` de ese perfil. Selecciona allí la cuenta unificada. No sustituye `~/.grok/auth.json`. Si ya existe un archivo de autenticación independiente de esa cuenta, puede referenciarse mediante `credentialSource.authFile`. El [ejemplo de dos cuentas](examples/x-subscription-profiles.json) muestra la estructura. Su bloque se añade al documento de perfiles existente sin reemplazar las otras cuentas.

La lectura admite archivos de autenticación con cualquier nombre. El login guiado exige que el archivo del perfil se llame `auth.json`, porque Grok escribe ese nombre dentro de `GROK_HOME`, y Codex hace lo mismo dentro de `CODEX_HOME`. Si el archivo tiene otro nombre, crea una cuenta administrada para iniciar sesión sin escribir sobre otra credencial.

El motor nativo no tiene una fuente de cookies de navegador que reutilizar. Una cuenta que solo está autenticada en la web necesita ese login separado. No se copian cookies a la configuración. Consultar el uso nunca inicia login ni abre un navegador. La validación de solo lectura solo acepta consultas de uso Grok o Cursor. Anteponer `KODEXBAR_QUOTAS_READ_ONLY=1` al comando evita la renovación de Grok, la creación automática de configuración y el fallback externo.

## Adaptadores de panel

Waybar y las bandejas de Linux y Windows conservan la periodicidad de la cuota y la identidad de Cursor y Grok. Agrupan únicamente las cuotas compartidas verificadas y muestran una sola medición, con prioridad para el período más reciente. El JSON de estado conserva `percentages.weekly` y añade `periods.weekly` para distinguir semana, mes y modalidad desconocida.

`kodexbar-panel` invoca primero el motor `kodexbar-quotas` que está a su lado y después el comando disponible en `PATH`. Muestra la línea compacta de cuotas usada por el conjunto (`Cx`, `Cl`, `Gk`, `Ag`, `Hm` y los demás proveedores devueltos), con uso de sesión y semanal cuando está disponible. Tiene un límite total de 20 segundos para el motor y devuelve un error corto en vez de un traceback cuando no hay datos de cuotas.

```bash
kodexbar-panel --format text
kodexbar-panel --format text --pango
kodexbar-panel --format waybar
kodexbar-panel --format json --providers codex,claude
kodexbar-panel --status-json
kodexbar-panel --waybar-snippet
```

### Waybar en Hyprland y Omarchy

Imprime el módulo listo para pegar y el ejemplo CSS con `kodexbar-panel --waybar-snippet`. Agrega el bloque `custom/kodexbar` a la configuración de Waybar y añade `custom/kodexbar` a `modules-left`, `modules-center` o `modules-right`. El módulo ejecuta `kodexbar-panel --format waybar`, usa el tipo de retorno JSON de Waybar y se actualiza cada 60 segundos. Su carga de texto y tooltip ya está escapada para Pango, así que deja desactivada la opción `escape` de Waybar para evitar un doble escape.

En Hyprland, agrega las reglas CSS comentadas del snippet a la hoja de estilo usada por tu configuración de Waybar, normalmente `~/.config/waybar/style.css`. En Omarchy, los temas sobrescriben el CSS de Waybar mediante `~/.config/omarchy/current/theme/waybar.css`, así que agrega las reglas en ese punto de enganche del tema. El instalador nunca modifica ninguna de esas configuraciones de usuario.

### Monitor genérico de XFCE

Agrega el complemento de panel **Generic Monitor**, abre sus propiedades y define **Command** como:

```bash
kodexbar-panel --format text --pango
```

Activa el marcado Pango en el complemento cuando esa opción esté disponible y usa un periodo de 60 segundos. El comando también funciona sin Pango, pero los colores de severidad solo se muestran con Pango activado.

## Indicador de bandeja

`kodexbar-tray` es un indicador StatusNotifierItem para KDE Plasma, COSMIC y GNOME. Obtiene su etiqueta compacta, tooltip, severidad y datos de proveedores desde `kodexbar-panel --status-json`, por lo que los umbrales de cuota siguen definidos en un único lugar. Su menú muestra cuotas por proveedor, permite actualizar de inmediato, abre el selector `ai` y sale. Se actualiza cada 300 segundos de forma predeterminada.

```bash
kodexbar-tray
kodexbar-tray --interval 600
kodexbar-tray --autostart-install
kodexbar-tray --autostart-remove
```

El instalador coloca el ejecutable en `~/.local/share/ai-cli-control/kodexbar-tray`, enlaza `~/.local/bin/kodexbar-tray` e instala sus tres iconos en `~/.local/share/icons/hicolor/scalable/apps/`. Nunca activa el inicio automático por sí solo. En ejecución necesita PyGObject con los enlaces Ayatana AppIndicator o AppIndicator. Instala `libayatana-appindicator` en Arch, `gir1.2-ayatanaappindicator3-0.1` en Debian o Ubuntu, o `libayatana-appindicator-gtk3` en Fedora. En GNOME también necesitas la extensión **AppIndicator and KStatusNotifierItem Support**.

En Windows el mismo punto de entrada delega en `kodexbar-tray-win`, un icono de bandeja nativo construido sobre pystray con una ventana tkinter de panel de cuotas y una entrada de inicio automático en HKCU Run. Ejecutado desde fuente necesita `pip install pystray pillow`; el build empaquetado para Windows incluye ambos. Consulta [las notas de empaquetado para Windows](../../packaging/windows/README.md).

## Desarrollo

```bash
make test
make check
make install
make uninstall
```

`make test` ejecuta pruebas unitarias de Python. `make check` ejecuta pruebas unitarias, compilación de Python, comprobaciones de sintaxis Bash y comprobaciones estáticas de seguridad. Las pruebas usan ejecutables temporales y nunca ejecutan actualizaciones reales de proveedores.

## Seguridad

Este proyecto no usa `eval`, `shell=True` ni `os.system`. No incluye credenciales ni configuración de proveedores. Lee [SECURITY.md](SECURITY.md) para reportar vulnerabilidades.

## Contribuir

Lee [CONTRIBUTING.md](CONTRIBUTING.md) antes de proponer un cambio. Las versiones se documentan en [CHANGELOG.md](CHANGELOG.md).

## Licencia y avisos

Copyright 2026 Ismael (Karasowl). Se publica bajo la [licencia MIT](LICENSE). Los avisos de productos de terceros están en [NOTICE.md](NOTICE.md).
