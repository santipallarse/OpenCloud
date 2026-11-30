# Optimizador PC

Optimizador y herramienta de diagnóstico para Windows 10/11, hecho en Python + PySide6.
Cada cambio que aplica es **reversible**, queda **registrado** y se **confirma** antes de hacerse.
Todas las métricas son **medidas reales**: si un dato no está disponible, se muestra "No disponible".

## Descargar y usar (sin saber de programación)

1. Ve a **[Releases](https://github.com/santipallarse/OpenCloud/releases/latest)** y descarga
   `OptimizadorPC-x.y.z-portable.zip`.
2. Botón derecho sobre el ZIP › **Extraer todo…**
3. Abre la carpeta **Optimizador PC** y ejecuta **OptimizadorPC.exe**. No hace falta instalar nada.

Si Windows muestra **«Windows protegió su PC»**, pulsa **Más información › Ejecutar de todas formas** (el
programa no lleva firma digital de pago). En equipos con el **Control inteligente de aplicaciones** de
Windows 11 activado no se puede abrir; no desactives esa protección (no se puede volver a activar sin
reinstalar Windows). Más detalles en el `LÉEME.txt` del ZIP y en el [manual de uso](docs/MANUAL.md).

Requisitos: Windows 10 (1809 o posterior) u 11, 64 bits. No se conecta a internet.

---

## Requisitos para desarrollo

- Windows 10 u 11 (64 bits)
- Python 3.12
- Espacio: ~320 MB para el entorno de desarrollo

## Ejecutar (desarrollo)

Doble clic en `ejecutar.bat`. La primera vez crea el entorno virtual en
`%USERPROFILE%\.venvs\optimizadorpc` (fuera de OneDrive, para que no sincronice
miles de archivos) e instala las dependencias **sin caché de pip** (no ocupa espacio extra).

Manualmente:

```powershell
python -m venv "$env:USERPROFILE\.venvs\optimizadorpc"
& "$env:USERPROFILE\.venvs\optimizadorpc\Scripts\python.exe" -m pip install --no-cache-dir -r requirements.txt
& "$env:USERPROFILE\.venvs\optimizadorpc\Scripts\python.exe" main.py
```

Para desinstalar el entorno de desarrollo: borra `%USERPROFILE%\.venvs\optimizadorpc`.

## Compilar el ejecutable, el ZIP portable y el instalador

```powershell
powershell -ExecutionPolicy Bypass -File build\build.ps1
```

Además de lo de abajo, crea `instalador\OptimizadorPC-x.y.z-portable.zip` (programa + manual + `LÉEME.txt` +
licencias de terceros) y su huella SHA-256.

1. Genera el icono (`assets\app.ico`) y la información de versión.
2. Compila con PyInstaller (modo carpeta, sin consola, sin UPX) en `%USERPROFILE%\OptimizadorPC_build`
   (fuera de OneDrive). Resultado: `dist\OptimizadorPC\OptimizadorPC.exe` (~140 MB la carpeta).
3. Ejecuta la **autoprueba** del ejecutable (`OptimizadorPC.exe --selftest resultado.json`): abre todas las
   páginas sin cambiar nada, comprueba el monitor y PresentMon, y falla si algo no funciona.
4. Si [Inno Setup 6](https://jrsoftware.org/isinfo.php) está instalado, crea el instalador
   ([build/installer.iss](build/installer.iss)) y lo copia a `instalador\`.

**Firma de código:** ni el programa ni el instalador están firmados. En equipos con el **Control
inteligente de aplicaciones** de Windows 11 activado, el instalador sin firmar se bloquea («Una directiva
de Control de aplicaciones bloqueó este archivo»); el programa portable sí se ejecuta. Para distribuirlo
sin bloqueos hay que firmar ambos con un certificado de firma de código (p. ej. con `signtool`) antes de
compilar el instalador.

Manual de uso para el usuario final: [docs/MANUAL.md](docs/MANUAL.md).

## Pruebas

```powershell
& "$env:USERPROFILE\.venvs\optimizadorpc\Scripts\python.exe" -m pytest -q
```

## De dónde sale cada dato

| Métrica | Fuente | Notas |
|---|---|---|
| CPU total y velocidad | Contadores de Windows `% Processor Utility` / `Processor Performance` | Mismo método que el Administrador de tareas |
| CPU por núcleo | psutil | |
| GPU (uso) | Contadores `GPU Engine` + DXGI para identificar cada tarjeta | Uso del motor más cargado, como el Administrador de tareas. Puede diferir de `nvidia-smi`, que mide otra cosa |
| VRAM | Contadores `GPU Adapter Memory` | |
| Temperatura GPU | NVML (solo NVIDIA) | AMD/Intel: no hay API pública fiable |
| Temperatura CPU | — | **No disponible**: requiere un driver de kernel de terceros (WinRing0) que Defender bloquea por vulnerable. No se usa |
| Zona térmica ACPI | Contador `Thermal Zone Information` | Sensor del firmware; no es necesariamente el núcleo de la CPU |
| RAM, comprometida, caché | psutil + `GetPerformanceInfo` + contadores de memoria | |
| Disco | psutil (lectura/escritura) + `% Idle Time` | |
| Procesos | psutil (memoria privada y CPU normalizada) | Los procesos protegidos sin permiso se omiten |

## Módulo de memoria RAM

- **Composición real**: en uso, modificada, en espera (caché) y libre, con los mismos contadores que usa Windows.
- **Tu memoria**: instalada frente a utilizable (y la reservada por la gráfica integrada), módulos,
  velocidad, ranuras libres y archivo de paginación.
- **Aplicaciones por consumo**: procesos agrupados por programa (un navegador con 30 procesos es
  una fila), con memoria privada, memoria en RAM física y tendencia de los últimos 5 minutos.
- **Posibles fugas**: se marca un programa solo si su memoria crece de forma sostenida y casi
  lineal durante ≥ 10 min (≥ 150 MB y ≥ 25 %, ≥ 5 MB/min, R² ≥ 0,8). Ver [leaks.py](app/core/memory/leaks.py).
- **Recomendaciones** a partir de datos medidos ([advisor.py](app/core/memory/advisor.py)).
- **Cierre seguro**: primero como pulsar la X (el programa puede pedir guardar); solo si sigue
  abierto se ofrece forzar el cierre, con aviso. Nunca procesos del sistema, servicios, antivirus
  ni antitrampas de juegos.
- **Sin «liberadores de RAM»**: vaciar la memoria a la fuerza empeora el rendimiento; la app no lo hace.

## Módulo de aplicaciones de inicio

- Lee las mismas fuentes que el Administrador de tareas: claves `Run` del usuario y del equipo
  (64 y 32 bits), carpetas de Inicio y tareas de inicio de las apps de la Microsoft Store.
- **Activar/desactivar** escribe en `StartupApproved` (o en el estado de la tarea de la Store),
  igual que el Administrador de tareas: no se borra ni desinstala nada, y el cambio se ve allí.
  Cada cambio pasa por la capa de seguridad y se puede deshacer.
- **Recomendaciones conservadoras** ([advisor.py](app/core/startup/advisor.py)): controladores de
  hardware y antivirus → mantener; lanzadores, chats y actualizadores → desactivar; nube y
  utilidades del fabricante → según uso. Detecta entradas esenciales desactivadas (p. ej. el icono
  de Seguridad de Windows o el servicio de audio) y propone reactivarlas.
- **Nunca desactiva** el icono de Seguridad de Windows.
- **Impacto medido**: memoria que usa ahora cada programa de la lista. Con permisos de
  administrador, la duración real de los últimos arranques (registro de eventos de Windows).
- Lista (solo lectura) de tareas programadas de otros programas que se ejecutan al iniciar.

## Módulo de procesos en segundo plano

- **Clasificación** de cada programa: *Abierta* (tiene ventana en tu escritorio), *Segundo plano*
  (tuyo, sin ventana), *Servicio* (sesión 0) o *Sistema*. Etiquetas: antitrampas, seguridad,
  lanzador, superposición, actualizador, componente web, fabricante, ejecutable en carpeta temporal.
- **Consumo por programa**: CPU y E/S como media del último minuto, GPU (motor más cargado) y VRAM
  por proceso (los valores imposibles que a veces da Windows se descartan), memoria.
- **Servicios dentro de cada proceso** (qué hay dentro de cada `svchost.exe`).
- **Detección** de programas sin ventana que consumen CPU (≥ 5 %), GPU (≥ 5 %) o disco
  (≥ 5 MB/s) de media durante al menos 30 s, o que retienen ≥ 300 MB. Las aplicaciones abiertas no
  se señalan. Aviso de seguridad si algo se ejecuta desde una carpeta temporal.
- **Acciones**: cerrar (cierre seguro), *bajar prioridad* (reversible, dura hasta que el programa
  se cierra; nunca se sube a alta/tiempo real) y abrir la ubicación del archivo.
- **Nunca** se cierra ni se cambia la prioridad de procesos del sistema, servicios, antivirus,
  antitrampas o procesos cuya sesión no se puede confirmar como tuya.

## Modo Gaming

- **Biblioteca**: juegos de Steam, Epic, Xbox/Microsoft Store y Rockstar; juegos añadidos a mano; y
  juegos que se detectan solos al jugar (programa en primer plano que usa ≥ 40 % de la gráfica
  durante 20 s). Avisa si un juego está dentro de OneDrive.
- **Perfil por juego** con ajustes que se activan uno a uno, cada uno con su estado real en el equipo:
  - *Durante la partida* (se aplican al activar el modo gaming y se revierten al terminar): plan de
    energía de alto rendimiento; bajar la prioridad de programas en segundo plano.
  - *Permanentes* (quedan en el Historial): Modo juego de Windows; desactivar la grabación en
    segundo plano de la Game Bar; gráfica dedicada para el juego (portátiles con dos gráficas);
    programación de GPU por hardware (admin + reinicio).
- **Modo automático opcional** por juego: se activa al abrir el juego y se revierte al cerrarlo. Nunca
  cierra programas por su cuenta.
- **Recuperación**: si la aplicación se cierra durante una partida, al volver a abrirla revierte los
  ajustes de la sesión. Si cambiaste algo a mano durante la partida, se respeta tu cambio.
- **Fortnite**: lee `GameUserSettings.ini` y recomienda, según tu VRAM y RAM, bajar sombras, efectos,
  posprocesado, vegetación, suavizado, texturas y distancia de visión, y desactivar VSync. Nunca sube
  calidad ni cambia resolución o límite de FPS. Solo con el juego cerrado; copia exacta del archivo y
  se puede deshacer.
- **Partidas grabadas** automáticamente (≥ 1 min): CPU, uso de la gráfica, VRAM, temperaturas, RAM,
  CPU y memoria del juego, y CPU usada por el resto. **Comparación** entre dos partidas.
- **FPS reales con PresentMon** (herramienta oficial de Intel, MIT, en `tools/presentmon`): FPS medios,
  FPS del 1 % más lento y tiempo entre fotogramas, en directo y en cada partida grabada. Lee los eventos
  de presentación de Windows (ETW) sin inyectarse en el juego. Solo se ejecuta si su huella SHA-256 es
  la conocida o lleva firma válida de Intel. Funciona sin administrador si el usuario está en el grupo
  «Usuarios del registro de rendimiento». Si el juego está en pausa (sin foco), no hay FPS que medir.
- **Nunca** se toca el proceso del juego (los antitrampas podrían detectarlo) ni se desactivan
  protecciones de Windows.

## Tweaks

Página que aplica de una vez los ajustes elegidos ([app/core/tweaks](app/core/tweaks/__init__.py)).
Solo ajustes documentados de Windows, cada uno con su estado real y reversible desde el Historial o
con **Deshacer los tweaks**. Ninguno desactiva protecciones.

- **FPS y respuesta**: Modo juego; sin grabación en segundo plano (Game DVR); optimizaciones para
  juegos en ventana (Windows 11, conserva el resto de `DirectXUserGlobalSettings`); programación de
  GPU por hardware; prioridad multimedia para juegos (MMCSS: `SystemResponsiveness` y tarea
  «Games»); sin transparencias; sin aceleración del ratón; plan de alto rendimiento permanente
  (desmarcado por defecto: el Modo Gaming ya lo activa solo durante la partida).
- **Red y latencia**: `NetworkThrottlingIndex` desactivado; TCP sin retardo (`TcpAckFrequency` y
  `TCPNoDelay`) solo en las conexiones con IP; Optimización de distribución sin P2P.
- Cada tweak dice con honestidad cuándo se nota (p. ej. Nagle solo afecta a juegos TCP; Fortnite
  usa UDP). Sin permisos de administrador se aplican solo los que no los necesitan.

## Limpieza y almacenamiento

- **Qué se limpia** ([targets.py](app/core/cleanup/targets.py)): temporales del usuario y de Windows
  (solo > 24 h), miniaturas, caché de DirectX, informes de errores; opcionales y desmarcados por
  defecto: caché de sombreadores de la gráfica (provoca tirones al regenerarse), volcados de
  pantallazos azules (sirven para diagnosticar) y caché de navegadores (requiere cerrarlos).
- **Seguridad del borrado**: vista previa con tamaños y lo más grande de cada categoría; confirmación
  (no se puede deshacer); se vuelve a comprobar cada archivo antes de borrarlo (ruta dentro de la
  carpeta, exclusiones, protección, antigüedad); se omiten archivos en uso; **nunca se siguen enlaces
  ni uniones** de carpetas; nunca se borra la carpeta raíz.
- **Exclusiones**: `%TEMP%\claude` (datos de las sesiones de Claude Code) por defecto, más las carpetas
  que añadas.
- **Registro**: cada limpieza queda en el registro de actividad y en `logs\limpieza_*.txt` con la lista
  de archivos borrados; se mide el espacio libre antes y después.
- **Unidades**: modelo, SSD/HDD, NVMe/SATA y estado del disco.
- **Qué ocupa más**: análisis de la carpeta de usuario (o cualquier otra) hasta 3 niveles y los 25
  archivos más grandes, con «Abrir ubicación». Los archivos de OneDrive solo en la nube se cuentan
  aparte. **La aplicación nunca borra archivos del usuario**: solo los muestra.
- Papelera (vaciar con confirmación), tamaño del archivo de paginación y de hibernación, acceso al
  Sensor de almacenamiento de Windows.

## Diagnóstico de hardware

- **Inventario** ([inventory.py](app/core/hardware/inventory.py)): equipo, placa, BIOS, Windows (edición,
  versión y compilación reales), procesador, gráficas (VRAM, controlador, PCIe, frecuencias), módulos de
  RAM (velocidad, canal, ranuras), discos (tipo, bus, estado; temperatura y desgaste con admin),
  pantallas (resolución del escritorio, nativa y frecuencia máxima), batería (salud y ciclos),
  controladores de gráfica/sonido/red y dispositivos con errores.
- La resolución se lee de la **configuración del escritorio**, no del modo actual: un juego a pantalla
  completa la cambia temporalmente.
- **Diagnóstico** ([analysis.py](app/core/hardware/analysis.py)): dispositivos con errores, resolución no
  nativa, pantalla por debajo de su frecuencia máxima, RAM en un canal o más lenta de lo que admite,
  poca RAM, controladores antiguos, enlace PCIe reducido, HDD como disco del sistema, poco espacio,
  salud de batería, BIOS antigua, temperatura de la gráfica en partidas.
- **Cuello de botella en juegos**, a partir de las partidas grabadas: gráfica al máximo, limitado por el
  procesador (núcleo más cargado ≥ 90 % con gráfica < 75 %), limitado por la RAM o con margen (límite
  de FPS/VSync).
- **Exportar informe** de texto (y copiarlo al portapapeles).

## Configuración de Windows

- **Comprobaciones** ([checks.py](app/core/windows/checks.py)): Defender en tiempo real y contra alteraciones,
  firewall, UAC, SmartScreen (incluida una directiva que lo apague), Windows Update, SysMain y Prefetcher
  (compresión de memoria y precarga), archivo de paginación, extensiones ocultas y planes de energía. Si se
  puede corregir de forma reversible se ofrece la acción; si no, el panel de Windows. **La aplicación
  nunca desactiva protecciones** y nunca modifica Windows Update ni Defender.
- **Servicios** ([services.py](app/core/windows/services.py)): lista blanca revisada (telemetría, Xbox,
  utilidades del fabricante, servicios prescindibles y SysMain). Se recomienda «Manual» para lo
  prescindible; cambio reversible del tipo de inicio (admin, efecto al reiniciar).
- **Planes de energía**: activar cualquier plan (sin admin) y eliminar duplicados o dañados conservando el
  activo y los de Windows; cada plan se exporta antes y se restaura al deshacer (admin).
- **Efectos visuales**: transparencias y animaciones, reversibles.
- **Aplicaciones instaladas**: tamaño, fecha, si está abierta y último uso (solo cuando Windows lo registra
  de verdad: con Prefetcher y SysMain activos; si no, «Sin datos»). «Desinstalar» abre el desinstalador
  del propio programa.

## Análisis inteligente y medición antes/después

- **Recomendaciones unificadas** ([recommendations.py](app/core/analysis/recommendations.py)): reúne las de
  Windows, inicio, hardware, memoria, procesos, limpieza y juegos; quita duplicados y ordena por importancia
  (importante / recomendable / informativo). Las que tienen acción se aplican desde ahí (con confirmación e
  Historial); todas llevan a su página. Si un módulo falla, se indica y el resto se muestra.
- **Medición en reposo** ([measurement.py](app/core/analysis/measurement.py)) durante 60 s con las muestras
  reales del monitor: CPU, RAM en uso, memoria comprometida, procesos, programas en segundo plano y su memoria,
  programas al inicio, servicios en ejecución, disco, gráfica y temperatura.
- **Comparación** entre dos mediciones: diferencia por métrica con tolerancia al ruido («igual» si no supera
  el umbral), **cambios del Historial aplicados entre ambas**, y avisos si las condiciones no eran
  comparables (otras aplicaciones abiertas, una recién encendido y otra no).

## Seguridad (cómo se aplica cualquier cambio)

Ningún módulo modifica Windows directamente. Todo cambio es una *acción* que pasa por
`SafetyManager` ([app/core/safety/manager.py](app/core/safety/manager.py)):

1. **Protecciones**: se rechaza cualquier acción sobre servicios esenciales (Defender,
   Windows Update, Firewall, cifrado…), archivos de Windows/Program Files o claves de
   registro de seguridad ([protected.py](app/core/safety/protected.py)).
2. **Permisos**: si hace falta administrador y no lo hay, se explica y no se hace nada.
3. **Confirmación**: un diálogo muestra el cambio exacto (valor actual → nuevo), el
   beneficio, el riesgo y si necesita reinicio.
4. **Copia de seguridad**: se guarda el valor anterior en el diario y la clave completa
   en un `.reg`. Opcionalmente, un punto de restauración de Windows.
5. **Aplicar y verificar**: tras aplicar se comprueba que el cambio está hecho de verdad.
6. **Reversión automática**: si algo falla a medias, se vuelve al estado anterior.
7. **Deshacer**: cada cambio se deshace por separado desde *Historial*, o todos con
   *Restaurar todo*. Si otro programa modificó el valor después, se avisa antes.
8. **Recuperación**: si la aplicación se cierra de golpe mientras aplica algo, al
   volver a abrirla revierte ese cambio incompleto.

## Datos y registros

Se guardan en `%LOCALAPPDATA%\OptimizadorPC\`:

| Carpeta | Contenido |
|---|---|
| `journal.db` | Diario de cambios (estado anterior/posterior) y registro de actividad |
| `backups\` | Copias `.reg` de cada clave antes de modificarla |
| `logs\app.log` | Registro técnico (rotativo, máx. ~6 MB) |

## Estructura

```
main.py                    Punto de entrada
app/core/monitor/          Motor de monitorización (sin Qt)
  pdh.py                   Contadores de rendimiento de Windows
  dxgi.py                  Enumeración de GPUs (nombre, VRAM, LUID)
  gpu.py                   Uso de GPU por motor + temperatura NVIDIA
  system.py                CPU, RAM, disco, zonas térmicas
  processes.py             Procesos con CPU y memoria privada
  health.py                Reglas del estado general (umbrales visibles)
  sampler.py               Combina todo en una instantánea
app/core/memory/           Análisis de memoria (sin Qt)
  apps.py                  Agrupación de procesos por aplicación
  leaks.py                 Detector de posibles fugas
  advisor.py               Recomendaciones
  hardware.py              Módulos, RAM instalada, archivo de paginación
app/core/processes/        Procesos (sin Qt)
  closer.py                Cierre seguro de aplicaciones
  inventory.py             Clasificación, etiquetas y medias de actividad
  detector.py              Consumo innecesario en segundo plano
  priority.py              Bajar prioridad (reversible)
  services.py, windows.py  Servicios por proceso y ventanas visibles
app/core/startup/          Aplicaciones de inicio (sin Qt)
  entries.py               Lectura de todas las fuentes y su estado
  actions.py               Activar/desactivar reversible
  advisor.py               Recomendación por entrada
  impact.py                Memoria en uso y duración de arranques
  tasks.py                 Tareas programadas al iniciar (solo lectura)
app/core/gaming/           Modo gaming (sin Qt)
  library.py               Juegos (lanzadores, a mano, detectados al jugar)
  tweaks.py                Ajustes seguros con su estado real
  power.py                 Planes de energía (API powrprof)
  fortnite.py              Ajustes de vídeo de Fortnite
  profiles.py, session.py  Perfiles por juego y sesión con recuperación
  recorder.py              Grabación y comparación de partidas
  fps.py                   FPS con PresentMon (verificado)
tools/presentmon/          PresentMon 2.6.0 de Intel + licencia MIT
app/core/cleanup/          Limpieza y almacenamiento (sin Qt)
  targets.py               Qué se limpia, vista previa y borrado seguro
  storage.py               Unidades, análisis de carpetas, Papelera
app/core/hardware/         Diagnóstico de hardware (sin Qt)
  inventory.py, analysis.py, report.py
app/core/windows/          Configuración de Windows (sin Qt)
  checks.py, services.py, visual.py, apps.py
app/core/analysis/         Recomendaciones unificadas y medición antes/después
app/core/safety/           Capa de seguridad (sin Qt)
  files.py                 Edición reversible de archivos .ini
  protected.py             Lo que nunca se toca
  actions.py               Acción reversible (base de toda optimización)
  registry.py              Lectura/escritura segura del registro + copia .reg
  journal.py               Diario SQLite de operaciones y eventos
  manager.py               Aplicar, verificar, deshacer, recuperar
  restore_point.py         Puntos de restauración de Windows
app/ui/                    Interfaz PySide6
  safety_bridge.py         Confirmación + ejecución segura desde la interfaz
  pages/history.py         Historial, deshacer, restaurar todo
  monitor_service.py       Hilo de muestreo (la ventana nunca se congela)
  pages/dashboard.py       Panel principal
  widgets.py               Gráficos en vivo, tarjetas, rejilla adaptable
app/utils/                 Permisos, rutas, registro, versión de Windows
tests/                     Pruebas con pytest
```

## Estado del desarrollo

| Etapa | Módulo | Estado |
|---|---|---|
| 0 | Esqueleto, tema, menú, permisos, registro | ✅ |
| 1 | Monitorización + Panel principal | ✅ |
| 2 | Seguridad: diario, copias, restaurar, deshacer | ✅ |
| 3 | Memoria RAM | ✅ |
| 4 | Aplicaciones de inicio | ✅ |
| 5 | Procesos en segundo plano | ✅ |
| 6 | Modo Gaming (Fortnite y otros) + FPS con PresentMon | ✅ |
| 7 | Limpieza y almacenamiento | ✅ |
| 8 | Diagnóstico de hardware | ✅ |
| 9 | Servicios, energía y configuración | ✅ |
| 10 | Análisis inteligente + medición | ✅ |
| 11 | Ejecutable, instalador y manual | ✅ (instalador sin firmar: bloqueado por el Control inteligente de aplicaciones) |
| 12 | Tweaks de FPS y red (v1.1.0) | ✅ |
