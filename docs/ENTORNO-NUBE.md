# KodexBar Suite en la nube de Claude Code

Todo el desarrollo se puede hacer en una sesión de Claude Code en la nube, sin usar la computadora de Ismael. Sirve
cualquier cuenta que tenga conectado el repositorio, con su entorno Default. No hay nada que configurar.

## Cómo se usa

En claude.ai/code, en el teléfono o en la app de escritorio, abre una sesión en la nube con el repositorio
`Karasowl/KodexBar-Suite` y el entorno Default. Desde una terminal, `claude --cloud "<tarea>"` hace lo mismo.

Al abrirse, `.claude/settings.json` corre `scripts/cloud-setup.sh`. En unos 20 segundos instala lo que falta para las
pruebas y los paquetes, trae la historia completa de git y pone la firma de los commits.

La máquina se pausa tras unos minutos sin uso y después puede borrarse. Lo que no esté en una rama de GitHub se pierde.

## Qué se puede hacer

| Trabajo | En la nube |
| --- | --- |
| Motor, `ai`, widget e instaladores: cambiarlos y probarlos | Sí |
| Ver el widget en Plasma 6 | Sí, en fotos y con cuotas de ejemplo |
| Paquetes DEB, RPM y `.plasmoid`, y las recetas de AUR | Sí |
| Página web | Sí. Vercel la publica cuando el cambio llega a `main` |
| Instalador de Windows, y pruebas en Debian, Fedora, Arch, AlmaLinux y Python 3.10 | Los hace GitHub Actions en cada rama subida |
| Subir una rama y abrir un PR | Sí, con `gh api`. `gh pr` y `gh issue` fallan ahí |
| Preparar una versión nueva | Sí, menos la etiqueta |
| Crear la etiqueta de la versión | No. Se crea en GitHub |
| Publicar en AUR | No. Necesita la llave SSH de Ismael |
| Publicar en KDE Store | No. Necesita la sesión de Ismael en el navegador |
| Ver las cuotas reales | No. El motor las lee de las cuentas abiertas en cada computadora |

## Pruebas

Mientras se trabaja, solo las de lo que se tocó:

```bash
cd packages/ai-cli-control && python3 -m unittest tests.test_kodexbar_panel -v
node --test packages/kodexbar/tests/provider-logic.test.js
bash packages/kodexbar/scripts/validate.sh
```

Todas, una sola vez, antes de entregar:

```bash
make check && python3 tests/test_root_install.py
```

## Ver el widget

```bash
bash scripts/widget-preview.sh
```

Abre el widget de verdad en Plasma 6, dentro de un contenedor, y deja las fotos en `tmp/widget-preview/`. La primera vez
tarda entre dos y tres minutos, porque arma el contenedor. Claude corta un comando a los dos minutos si no se le pide
otro límite, así que esa vez córrelo con 10 minutos. Después tarda unos 15 segundos.

- Cada `X,Y` es un clic en ese punto y una foto más. `bash scripts/widget-preview.sh 313,226 497,226` abre la pestaña
  Skills y después las preferencias.
- `--light`, antes de los clics, usa los colores claros.
- Las cuotas y los costos de ejemplo están en `scripts/widget-preview/kodexbar-quotas`. Para ver otro caso, se cambian
  ahí.
- Si el widget tiene un error, el comando muestra el archivo y la línea, y falla.

## Paquetes

```bash
make deb
make rpm
bash packaging/kde-store/build-plasmoid.sh
```

El RPM hecho aquí sirve para revisar la receta. El que se publica lo construye GitHub Actions en Fedora y AlmaLinux.

Cuando cambia un `PKGBUILD`, su `.SRCINFO` se regenera desde la carpeta de esa receta, `packaging/aur` o
`packaging/aur-codexbar-cli-bin`:

```bash
runuser -u nobody -- env PACMAN=true {BUILDDIR,PKGDEST,SRCDEST,SRCPKGDEST,LOGDEST}=/tmp makepkg --printsrcinfo > .SRCINFO
```

## Página web

```bash
python3 -m http.server 8000 -d site
google-chrome --headless --no-sandbox --screenshot=/tmp/site.png --window-size=1280,900 http://127.0.0.1:8000/
```

En esa foto salen rotas las insignias de GitHub, porque la red de la nube no permite `img.shields.io`. No es un fallo de
la página.

## Abrir un PR

```bash
gh api -X POST repos/Karasowl/KodexBar-Suite/pulls -f title="<título>" -f head="<rama>" -f base=main -f body="<texto>"
```

## Publicar una versión

1. En la nube, cambia el número de versión en los mismos archivos que el commit `baaddc1`, corre todas las pruebas y
   abre el PR.
2. Con el PR en `main`, Ismael crea la etiqueta `vX.Y.Z` en GitHub, en Releases, con "Draft a new release". También se
   puede desde el teléfono. GitHub Actions arma los paquetes de Linux y el instalador de Windows y los agrega ahí.
3. En la nube, pon en `packaging/aur` la suma del archivo de esa etiqueta, como el commit `093aa86`, y abre otro PR.
4. AUR y KDE Store se publican desde la computadora de Ismael.
