# KodexBar Suite

[Read in English](README.md)

> Cuotas ordenadas de proveedores de IA en tu panel de KDE Plasma.

[![Plasma 6](https://img.shields.io/badge/KDE%20Plasma-6-1d99f3?style=flat-square)](https://kde.org/plasma-desktop/)
[![CodexBar CLI](https://img.shields.io/badge/powered%20by-CodexBar%20CLI-0a0a0c?style=flat-square)](https://github.com/steipete/CodexBar)
[![Licencia: MIT](https://img.shields.io/badge/license-MIT-6e5aff?style=flat-square)](LICENSE)

KodexBar Suite es un monitor de cuotas de IA para KDE Plasma 6 y Linux. Ofrece un resumen compacto configurable en el panel y un popup completo para Claude Code, OpenAI Codex, Cursor, Grok, OpenCode Go, Hermes, Devin, Antigravity y otros proveedores devueltos por la [CLI CodexBar](https://github.com/steipete/CodexBar). Los créditos restantes de Hermes salen del login local de Nous Portal. Los porcentajes restantes de Devin salen del login local de Devin. También incluye un visor opcional de modelos locales y un inventario de skills entre proveedores.

Este paquete también se mantiene dentro del [monorepo KodexBar Suite](../../README.es.md). Desde la raíz de ese repositorio, usa `./install.sh` para instalarlo junto con `ai-cli-control`. El paquete todavía puede validarse e instalarse por separado.

![Captura de KodexBar Suite](screenshot.png)

## Funciones

- Marca el tiempo transcurrido con una línea de contraste en las barras de cuota, actualizada cada 30 segundos mientras el popup está abierto. El consumo que supera la marca está por encima del ritmo medio de la ventana, así que su barra y el punto del panel se vuelven ámbar. Las ventanas sin datos temporales válidos no muestran marca. Se puede desactivar en Preferencias, en Popup, con **Mark elapsed time on quota bars**.
- Usa el diseño Signal Console seleccionado en un popup estable de 520 por 400. Una sola navegación con etiquetas conecta Proveedores, Local y Skills, mientras el proveedor activo recibe una identidad compacta, un resumen enfocado de cuotas, detalles propios del proveedor y una línea condensada de costo.
- Mantiene separado el botón de terminal **AI CLI Control** del tab de modelos locales. Su menú abre el selector o actualiza todas las CLI de proveedor.
- Añade un destino **Local** con etiqueta. Agrupa pesos instalados y montados, muestra estado, confianza de clasificación, rendimiento real cuando el runtime lo aporta, sparkline acotado de actividad y controles seguros de montar o desmontar.
- Añade un destino **Skills** con etiqueta. Una matriz compacta muestra cada skill frente a Codex, Claude, Grok, Gemini CLI, OpenCode y Hermes. Sus checkboxes preparan cambios por celda, por columna o para todos los destinos seguros.
- Conserva atenuados los modelos instalados sin montar, omite los que no están instalados y usa una lista local solo vertical. Así siguen disponibles proveedor, cuenta, plan, fuente, cuotas, créditos, coste, errores, caché y tira compacta sin desborde horizontal.
- Muestra una cuenta de proveedor a la vez, ordenada como Codex, Claude, Grok, Antigravity, Cursor, Hermes, Devin y después todos los demás proveedores habilitados.
- Mantiene separadas las cuentas repetidas con ordinales estables no sensibles en pestañas y salida compacta.
- Usa los SVG suministrados de Codex, Claude, Grok, Cursor, Hermes, Devin, Antigravity y Gemini, y mantiene distintas las identidades de Antigravity y Gemini.
- Agrega `compactProviderOrder`, una selección ordenada de proveedores para el panel compacto.
- Agrega `compactQuotaSelection`, una selección de cuotas para el panel compacto.
- Usa `codex,claude,grok,antigravity,opencodego,hermes,devin` como valor predeterminado.
- Compara los identificadores sin distinguir mayúsculas y elimina duplicados.
- Mantiene visibles como `ERR` los proveedores incluidos que devuelven errores.
- Omite proveedores no seleccionados únicamente en el panel compacto.
- Conserva todos los proveedores y cuotas detectadas en el popup.
- Siempre adquiere los proveedores habilitados en CodexBar. Los ajustes compactos nunca limitan la adquisición.
- Conserva varias cuentas devueltas con el mismo identificador de proveedor.
- Agrega ordinales estables como `Cx #1` y `Cx #2` sin exponer correos de cuentas.
- Muestra etiquetas compactas y porcentajes usados de las ventanas primaria y semanal en una línea.
- Muestra las ventanas adicionales seleccionadas con cualquier porcentaje de uso, sin umbral automático.
- Muestra ventanas estándar primarias, secundarias y terciarias en el popup cuando se conoce su uso o reinicio.
- Usa prefijos mínimos únicos y deterministas para cuotas adicionales, conservando `Fb` para Fable.
- Mantiene desplazamiento horizontal en las pestañas cuando el popup contiene muchos proveedores o cuentas.
- Muestra una sola vez cada resumen de costos por proveedor cuando varias cuentas comparten proveedor.
- Etiqueta la pestaña de Antigravity como `Antigravity` y presenta su encabezado completo como `Gemini (Antigravity)`.
- Colorea los puntos de estado compactos según el peor uso seleccionado, con advertencia al 50 por ciento, error al 80 por ciento y estado neutro cuando no hay uso disponible.
- Corrige el orden invertido de ventanas de Gemini cuando la CLI reporta una ventana primaria más larga que la secundaria.
- Conserva detalles específicos, reinicios, créditos, estado y resúmenes de costos del popup upstream.

## The X Subscription

Los planes Cursor fusionados muestran una sola cuota semanal llamada `The X Subscription`, con indicador `W` y sin otro presupuesto incluido de Other Models. Cursor legacy confirmado conserva sus dos presupuestos mensuales y el indicador `M`. Si se desconoce la modalidad, se muestra `?`, sin inventar un período mensual. Grok usa el tipo de período de su configuración actual de cuota.

Cursor y Grok se agrupan en una sola entrada únicamente cuando el motor aporta una prueba autenticada de que pertenecen a la misma cuenta xAI, equipo de facturación y cuota incluida. El popup y el panel compacto usan una medición, sin sumar ambas lecturas. El uso por producto forma parte de esa única barra, con ID, nombres y colores estables para Cursor, Grok Build, API, Imagine, Grok Chat, Grok Bot y Bugbot. Al cambiar de período, solo queda visible el más reciente. Dentro del mismo período se prefiere una lectura viva a otra en caché. El saldo prepago de Grok se conserva separado aunque Cursor aporte la medición de cuota, y un cero conocido más reciente sustituye al saldo anterior. Se omite cualquier desglose de otro período o que no coincida con el total elegido.

Sin esa prueba, las entradas permanecen separadas y muestran el identificador de cuenta. Mostrar el correo completo sigue siendo opcional. Los perfiles y sus cachés se mantienen separados aunque la cuota se agrupe en pantalla. Añadir la cuenta unificada como segundo perfil Grok conserva la original. Consulta las [instrucciones de cuentas del motor](../ai-cli-control/README.es.md#cuentas-grok-separadas-y-cuota-compartida-verificada).

La selección compacta por proveedor conserva los ordinales de las cuentas visibles aunque la cuota compartida elija otra fuente. El saldo mantiene su propia fecha y estado de caché, independientes de la medición de cuota.

## Requisitos

- KDE Plasma 6
- `kpackagetool6`
- `kodexbar-quotas` disponible en `PATH` para el motor local predeterminado, con `codexbar` upstream en `PATH` como respaldo por proveedor

Instala la CLI con Homebrew en Linux:

```sh
brew install steipete/tap/codexbar
codexbar --version
codexbar usage --format json --pretty
```

También puedes descargar un archivo de la CLI para Linux desde los [releases de CodexBar](https://github.com/steipete/CodexBar/releases/latest).

CodexBar administra las credenciales y los proveedores habilitados. Configura las CLI, sesiones OAuth o claves API que requieran tus proveedores.

## Advertencia de compatibilidad

Este fork usa intencionalmente el mismo identificador de plugin de Plasma que upstream, `org.kde.plasma.kodexbar`. Reemplaza una instalación upstream en el mismo lugar. No instales al mismo tiempo el widget upstream y este fork.

La configuración existente del widget de Plasma permanece asociada a ese identificador. Una migración única convierte la selección heredada y oculta de proveedor en la selección compacta. Un proveedor específico se convierte en ese identificador, `all` se convierte en un filtro compacto vacío y `detect` conserva el orden predeterminado. Un orden compacto ya personalizado nunca se sobrescribe.

## Instalación

Clona el fork e instálalo:

```sh
git clone https://github.com/Karasowl/KodexBar-Suite.git
cd KodexBar-Suite/packages/kodexbar
kpackagetool6 -t Plasma/Applet -i .
```

Si `kpackagetool6` informa que el paquete ya existe, usa el comando de actualización porque este fork reemplaza el mismo identificador:

```sh
kpackagetool6 -t Plasma/Applet -u .
```

Después agrega **KodexBar Suite** a un panel de Plasma si todavía no está presente.

## Actualización

Actualiza el clon y reemplaza el paquete instalado:

```sh
git pull --ff-only
kpackagetool6 -t Plasma/Applet -u .
```

Reinicia Plasma solamente si el shell no recarga automáticamente el paquete modificado:

```sh
plasmashell --replace
```

## Desinstalación

Elimina el identificador compartido del plugin:

```sh
kpackagetool6 -t Plasma/Applet -r org.kde.plasma.kodexbar
```

Esto elimina el paquete que ocupe ese identificador, ya sea KodexBar Suite o el widget KodexBar upstream.

## Uso

- Haz clic en el elemento del panel para abrir el popup.
- Usa el botón de actualización para consultar la CLI inmediatamente.
- Abre los ajustes del widget para elegir fuente, intervalo y campos del panel.
- Haz clic derecho en el widget y elige `Open AI CLI Control` para abrir el selector separado `ai`. Elige `Update all AI CLIs` para ejecutar el flujo existente de actualización de Codex, Claude, Grok y Antigravity.
- El widget siempre solicita los proveedores habilitados en CodexBar.
- Usa las casillas visibles de proveedores para elegir cuáles aparecen en la bandeja del sistema. Edita `Compact providers` cuando necesites un orden personalizado o un identificador adicional.
- Edita `Compact quotas` para seleccionar los valores de cuota mostrados en la bandeja del sistema.
- Deja vacío `Compact providers` para mostrar todos los proveedores devueltos en el orden de la CLI.
- Deja vacío `Compact quotas` para mostrar las etiquetas de proveedores sin valores de cuota.
- Abre el popup para ver todos los proveedores y cuotas detectadas sin importar la selección compacta.

La salida compacta predeterminada sigue esta forma:

```text
[icono Codex] S24% W61% | [icono Claude] ERR | [icono Grok] S8% W31% | [icono Antigravity] S0% W1%
```

`S` es el porcentaje usado de la ventana Session, conservada internamente como la clave de cuota `primary`. `W` es el porcentaje usado de la ventana semanal o secundaria. Los valores anteriores son ilustrativos y no son datos reales de una cuenta.

Cuando CodexBar devuelve varias cuentas del mismo proveedor, el panel compacto agrega ordinales no sensibles como `Cx #1` y `Cx #2`. Los ordinales permanecen visibles cuando se desactivan las etiquetas de proveedor. Los correos de cuenta permanecen limitados al campo opcional del popup.

La selección de cuotas predeterminada es `primary,weekly`. Estas claves globales se aplican a cada proveedor seleccionado para el panel compacto. Agrega `extras` para incluir la ventana terciaria estándar y todas las entradas de `extraRateWindows`. Para elegir valores individuales, usa claves calificadas por proveedor como `codex.primary`, `antigravity.tertiary`, `claude.weekly` y `claude.fable-only`. Una clave `extras` calificada, como `claude.extras`, selecciona su ventana terciaria y todas sus ventanas adicionales detectadas. Los títulos de cuotas adicionales se convierten en claves estables en minúsculas con palabras separadas por guiones. Sus etiquetas visibles usan el prefijo único más corto, con un mínimo de dos caracteres dentro del proveedor. Los títulos idénticos reciben ordinales. Cada bloque visual de proveedor tiene un límite y elide su texto con seguridad, mientras los valores completos permanecen disponibles en el modelo compacto.

### Adquisición y selección compacta

Cada actualización ejecuta la consulta predeterminada de uso de CodexBar sin sobrescribir `--provider`. Así, CodexBar respeta sus controles de proveedores habilitados y el popup recibe cada proveedor habilitado y cuenta devuelta. Se evita intencionalmente `--provider all` porque CodexBar 0.40.0 también devuelve proveedores deshabilitados con esa opción explícita.

La primera consulta sigue ejecutándose de inmediato al cargar el widget. Si un proveedor no tiene una lectura en caché y reporta un fallo transitorio de red, timeout o respuesta inválida, el widget reintenta solo ese proveedor una vez después de cinco segundos. Los límites de frecuencia, errores de autenticación, falta de entitlement y fallos permanentes vuelven a la cadencia configurada sin un reintento inmediato. Si el segundo intento falla, conserva visible el error exacto del proveedor.

`Compact providers` y `Compact quotas` solo controlan el resumen de la bandeja del sistema después de recibir la respuesta de la CLI. Nunca eliminan datos del popup. Una selección inválida de proveedor o cuota muestra `No selection` con un icono neutral, en vez de sugerir que Codex está seleccionado.

### Etiquetas de Gemini

El popup usa `Gemini (Antigravity)` para Antigravity y `Gemini` para el proveedor independiente de Gemini. Las etiquetas compactas también son distintas. Antigravity usa `Ag` y Gemini usa `Gm`, por lo que sus valores de cuota no se combinan visualmente.

## Ajustes

| Ajuste | Propósito |
| --- | --- |
| Command | Vacío o predeterminado usa `kodexbar-quotas` y reintenta con `codexbar` solo si falta el comando del motor. Un comando personalizado se usa solo. |
| AI CLI Control | Nombre o ruta completa del binario `ai` usado por las acciones del widget. |
| Skills engine | Nombre o ruta completa de `kodexbar-skills`. Vacío restaura el nombre predeterminado. |
| Source | `Best available`, `auto`, `web`, `cli`, `oauth` o `api`. |
| Refresh | Intervalo de consulta entre 10 y 3600 segundos. |
| Compact providers | Identificadores ordenados y separados por comas que usa la bandeja del sistema. Los chips visibles cubren los proveedores devueltos, como Codex, Claude, Grok, Antigravity, Cursor, OpenCode Go, Hermes y Devin. Vacío muestra todos los proveedores devueltos y nunca filtra el popup. |
| Compact quotas | Claves de cuota separadas por comas. Admite claves globales y calificadas por proveedor. Vacío muestra solo etiquetas y nunca filtra el popup. |
| Show provider in panel | Incluye el icono de cada proveedor seleccionado en el resumen compacto. |
| Show used percent in panel | Incluye porcentajes de uso en la salida compacta. |
| Show credits in panel | Incluye créditos disponibles como valores `Cr` en cada bloque compacto. Está desactivado de forma predeterminada. |
| Show email in widget | Muestra el correo de la cuenta en el popup cuando está disponible. |
| Fetch provider status | Solicita y muestra información del estado del proveedor. |
| Show local cost summary | Muestra estimaciones locales de tokens y costos cuando están disponibles. |

## Datos y privacidad

El widget ejecuta localmente `kodexbar-quotas usage --format json --json-only` de forma predeterminada y presenta el JSON devuelto. El motor usa `codexbar` upstream como respaldo por proveedor. Los resúmenes opcionales de costos son independientes del ciclo normal de uso de 60 segundos. Se actualizan como máximo cada 15 minutos desde los bytes añadidos a las sesiones locales de Codex y Claude. El scan completo de `codexbar cost` upstream se conserva como ancla contenida de 6 horas. Este repositorio no agrega un backend de proveedor, almacén de credenciales, servicio de telemetría ni servicio remoto de cuentas.

El tab Skills ejecuta `kodexbar-skills status`, que solo lee los directorios convencionales de cada proveedor. La actualización nunca modifica una skill. Una casilla marcada representa un enlace compartido. Una casilla mixta representa una copia independiente y una celda con conflicto queda bloqueada. Se pueden preparar cambios por celda, seleccionar una columna o usar **Sincronizar todos los proveedores**. **Previsualizar cambios** ejecuta un dry run. Solo una vista previa correcta habilita **Aplicar cambios**, que muestra una confirmación única antes de aplicar el lote exacto.

Activar una celda ausente crea un enlace simbólico hacia una fuente existente. Activar una copia idéntica la mueve primero a un respaldo con fecha. Desactivar solo retira un enlace compartido y nunca borra la fuente ni una copia independiente. Todo el lote vuelve a verificar fuentes y destinos después de la vista previa. Si cualquier objetivo cambió, cancela sin escribir. Un fallo durante la aplicación intenta revertir el lote completo.

CodexBar administra autenticación, configuración de proveedores, llamadas API y consultas de CLI. Revisa el [proyecto CodexBar](https://github.com/steipete/CodexBar) para conocer sus proveedores compatibles y el manejo de datos.

### Integración con AI CLI Control

KodexBar Suite puede abrir el selector instalado por separado de [ai-cli-control](https://github.com/Karasowl/ai-cli-control) desde el botón AI del popup o el menú contextual de Plasma. El widget no incrusta el selector ni copia su lógica de proveedores. `Open AI CLI Control` inicia `ai` en su propia ventana gráfica. `Update all AI CLIs` ejecuta `ai --update all` mediante Konsole y deja la terminal abierta para mostrar las versiones y el resumen. Cambia `AI CLI Control` en los ajustes si el ejecutable no se llama `ai` o está fuera de `PATH`.

## Validación

Ejecuta las pruebas deterministas y las comprobaciones estáticas:

```sh
scripts/validate.sh
```

La validación revisa JSON, XML, lógica con fixtures, QML, hashes de archivos conservados, patrones comunes de secretos, puntuación de documentos y errores de espacios.

Para inspeccionar los datos de la CLI antes de depurar el widget:

```sh
codexbar usage --format json --json-only --source auto | python3 -m json.tool
```

## Solución de problemas

| Síntoma | Solución probable |
| --- | --- |
| El widget muestra `No data` | Ejecuta el comando anterior y confirma que devuelve JSON útil. |
| Un proveedor incluido muestra `ERR` | Configura ese proveedor en CodexBar o inspecciona su error de CLI. |
| Falta un proveedor en la bandeja del sistema | Agrega su identificador exacto a `Compact providers`, o deja vacío el ajuste. |
| Falta una cuota en la bandeja del sistema | Agrega su clave global o calificada por proveedor a `Compact quotas`. El popup muestra el título detectado necesario para derivar una clave adicional. |
| La bandeja del sistema muestra `No selection` | Corrige una clave de proveedor o cuota en los ajustes compactos. El popup permanece completo. |
| El proveedor funciona en una terminal pero no en Plasma | Configura la ruta completa a `codexbar` porque Plasma puede no heredar el `PATH` del shell. |
| No aparece el estado | Activa **Fetch provider status**. |
| No aparece el resumen de costos | Ejecuta `codexbar cost --format json --pretty` y confirma que existen datos locales. |
| No aparece el inventario de skills | Ejecuta `kodexbar-skills status` y configura la ruta completa en **Skills engine** si Plasma no hereda el `PATH`. |
| Una skill muestra `Conflict` | Revisa las copias indicadas. KodexBar no elige ni sobrescribe contenido divergente. |

## Atribución y licencia

Mantenido por [Karasowl](https://github.com/Karasowl). Basado en el proyecto KodexBar original de [tylxr](https://github.com/tylxr59).

Los datos de uso son suministrados por la [CLI CodexBar](https://github.com/steipete/CodexBar), un proyecto independiente. Consulta [NOTICE.md](NOTICE.md) para ver los detalles de atribución.

Los iconos compartidos de navegación y utilidades se adaptan de [Tabler Icons](https://github.com/tabler/tabler-icons), usados bajo licencia MIT. La licencia incluida está en [`contents/icons/signal/LICENSE`](contents/icons/signal/LICENSE).

Distribuido bajo la licencia MIT original. Consulta [LICENSE](LICENSE). El archivo de atribución complementa la licencia y no la reemplaza.
