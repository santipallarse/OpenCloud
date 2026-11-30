# Optimizador PC — Manual de uso

Optimizador PC revisa tu equipo con Windows 10/11, te dice qué se puede mejorar con datos medidos y
aplica solo los cambios que tú confirmes. **Cada cambio queda registrado y se puede deshacer.**

---

## 1. Instalación

**Con el instalador** (`OptimizadorPC-x.y.z-instalador.exe`):
1. Ábrelo. No pide permisos de administrador: se instala en tu carpeta de programas.
   (Si quieres instalarlo para todos los usuarios, el instalador te ofrece esa opción.)
2. Marca «Crear un acceso directo en el escritorio» si lo quieres.
3. Al terminar, se abre el programa.

**Sin instalar (portable):** copia la carpeta `OptimizadorPC` y ejecuta `OptimizadorPC.exe`.

> Si el antivirus avisa al abrirlo la primera vez: los programas hechos con Python y empaquetados
> a veces dan «falsos positivos». El programa no se conecta a internet ni cambia nada sin preguntarte.

> **«Una directiva de Control de aplicaciones bloqueó este archivo»**: en Windows 11 con el
> **Control inteligente de aplicaciones** activado, Windows bloquea instaladores nuevos que no llevan
> firma digital. En ese caso usa la versión portable (la carpeta `OptimizadorPC`). **No desactives el
> Control inteligente de aplicaciones** para instalarlo: una vez desactivado, Windows no deja volver a
> activarlo sin reinstalar el sistema. Para distribuir el instalador sin este bloqueo hay que firmarlo
> con un certificado de firma de código.

**Requisitos:** Windows 10 (1809 o posterior) u 11 de 64 bits. Ocupa unos 140 MB instalado y usa unos
150 MB de memoria mientras está abierto.

---

## 2. Primeros pasos

1. Abre **Análisis** y pulsa **Analizar ahora**. Verás todas las recomendaciones del equipo:
   - **Importante**: problemas que conviene resolver (por ejemplo, una protección desactivada).
   - **Recomendable**: mejoras con efecto claro.
   - **Informativo**: datos útiles sin urgencia.
2. Opcional pero recomendado: en **Análisis › Medición antes y después**, elige «Antes de optimizar» y
   pulsa **Medir ahora** (1 minuto, sin usar el equipo).
3. Aplica las recomendaciones que quieras. Cada una muestra **exactamente** qué va a cambiar
   (valor actual → nuevo), su beneficio, su riesgo y si necesita reiniciar.
4. Reinicia si algún cambio lo pide y vuelve a medir con «Después de optimizar». Marca las dos
   mediciones y pulsa **Comparar**.

### Modo limitado y modo administrador
El programa arranca **sin permisos de administrador** («Modo limitado»): puedes ver todo y hacer la
mayoría de cambios de tu usuario. Algunos ajustes de todo el equipo (servicios, planes de energía,
SmartScreen, entradas de inicio «del equipo», puntos de restauración) necesitan administrador: pulsa
**Reiniciar como admin** en el menú lateral y acepta el aviso de Windows.

---

## 3. Las páginas, una a una

### Panel
Estado en tiempo real: procesador (total y por núcleo), gráfica (cada tarjeta por separado), memoria,
disco, temperaturas y procesos que más consumen. Arriba, el estado general con los problemas activos.

- La **temperatura del procesador no aparece**: Windows no la da sin instalar un controlador de terceros
  que Microsoft Defender bloquea por inseguro. El programa no lo usa.
- La «Zona térmica ACPI» es un sensor de la placa definido por el fabricante, no el núcleo del procesador.

### Memoria RAM
Qué ocupa tu memoria, agrupado por programa (los 30 procesos de un navegador cuentan como uno), con su
tendencia en los últimos 5 minutos. Detecta **posibles fugas de memoria** (programas cuya memoria crece
sin parar durante al menos 10 minutos) y da recomendaciones. Puedes **cerrar** un programa: primero
como si pulsaras la X (te preguntará si quieres guardar); si se queda en la bandeja, puedes forzarlo.

> **¿Por qué no hay botón de «liberar RAM»?** Vaciar la memoria a la fuerza hace que Windows tenga que
> volver a leer del disco lo que ya tenía, y el equipo va más lento justo después. Lo que funciona es
> que haya menos programas reservando memoria.

### Inicio
Lo que se abre solo al encender: las mismas entradas que el Administrador de tareas, más las apps de la
Microsoft Store y las tareas programadas de otros programas. **Desactivar no desinstala nada** y se ve
también en el Administrador de tareas. Los controladores (audio, touchpad) y antivirus se recomiendan
mantener; el icono de Seguridad de Windows nunca se desactiva.

### Procesos
Cada programa clasificado como *Abierta*, *Segundo plano*, *Servicio* o *Sistema*, con su consumo medio
del último minuto (procesador, gráfica, memoria de vídeo, disco). Avisa de programas sin ventana que
consumen recursos. Acciones: cerrar, **bajar prioridad** (cede el procesador al resto; dura hasta que
el programa se cierra) y abrir la ubicación del archivo. Nunca actúa sobre procesos del sistema,
servicios, antivirus ni antitrampas de juegos.

### Modo Gaming
1. **Tus juegos**: se detectan los de Steam, Epic, Xbox y Rockstar. Los que no vienen de una tienda se
   añaden solos la primera vez que los juegas con el programa abierto, o con **Añadir juego…**.
2. **Perfil del juego**: marca los ajustes que quieras. Cada uno indica si ya está aplicado.
   - *Durante la partida* (plan de alto rendimiento, bajar prioridad de programas en segundo plano):
     se aplican al pulsar **Activar modo gaming** y se deshacen al desactivarlo o al cerrar el juego.
   - *Permanentes* (Modo juego de Windows, grabación en segundo plano, gráfica dedicada, GPU por
     hardware): se aplican con **Aplicar ajustes permanentes** y se deshacen desde Historial.
   - **Automático** (opcional): el modo gaming se activa al abrir el juego. Nunca cierra programas.
3. **Fortnite**: recomienda ajustes de vídeo según tu tarjeta. Aplícalos con Fortnite cerrado.
4. **Partidas grabadas**: cada partida de más de 1 minuto se graba con FPS (medidos con PresentMon,
   de Intel), procesador, gráfica, memoria y temperaturas. Marca dos y pulsa **Comparar**.

> Si no aparecen FPS: el juego debe estar **en primer plano**. Muchos juegos se pausan al cambiar a
> otra ventana, y entonces no hay fotogramas que medir. Juega con el programa en segundo plano.

### Tweaks
Aplica de una vez una serie de ajustes de Windows para FPS, respuesta y red. Cada fila dice si ya
está **aplicado**, **pendiente** o **no disponible** en tu equipo, y qué puede aportar.

- **FPS y respuesta**: Modo juego, sin grabación en segundo plano, optimizaciones para juegos en
  ventana (Windows 11), programación de GPU por hardware, prioridad multimedia para juegos, sin
  transparencias, sin aceleración del ratón y, opcionalmente, plan de alto rendimiento permanente.
- **Red y latencia**: sin limitación de red con audio de fondo, TCP sin retardo (Nagle) en la
  conexión activa y no compartir actualizaciones con otros equipos.

Marca los que quieras y pulsa **Aplicar tweaks seleccionados**: verás la lista exacta de cambios y
podrás crear un punto de restauración. Los marcados «administrador» necesitan **Reiniciar como
admin**; los marcados «reiniciar» hacen efecto tras reiniciar Windows. **Deshacer los tweaks**
restaura los valores anteriores de todos los aplicados desde esta página.

> Ningún tweak garantiza más FPS: depende del juego y del equipo. Para saberlo, graba una partida
> en Modo Gaming antes y otra después y compáralas.

### Limpieza
- **Unidades**: tipo de disco y estado.
- **Archivos temporales y cachés**: vista previa con tamaños antes de borrar. Solo carpetas que Windows
  y los programas recrean solos. **Borrar no se puede deshacer**, por eso se confirma y se guarda la
  lista de lo borrado. La caché de sombreadores de la gráfica viene desmarcada: borrarla provoca tirones
  en los juegos hasta que se regenera. Puedes excluir carpetas con **Carpetas excluidas…**.
- **Qué ocupa más**: analiza tu carpeta de usuario y muestra las carpetas y archivos más grandes con
  «Abrir ubicación». **El programa nunca borra tus archivos**: decides tú.

### Windows
- **Seguridad y configuración**: comprueba Defender, firewall, control de cuentas, SmartScreen, Windows
  Update, la compresión de memoria (SysMain), la precarga de programas y más. Si algo se puede corregir,
  ofrece el botón; si no, abre el panel de Windows correspondiente.
- **Servicios ajustables**: solo una lista revisada. Lo prescindible se pone en «Manual» (Windows lo
  arranca si hace falta). Los servicios esenciales no se tocan nunca.
- **Planes de energía**: activa cualquiera o elimina duplicados (se guarda una copia de cada uno).
- **Efectos visuales**: transparencias y animaciones.
- **Aplicaciones instaladas**: tamaño, fecha y último uso (si Windows lo registra). «Desinstalar» abre
  el desinstalador del propio programa.

### Hardware
Inventario completo (equipo, BIOS, Windows, procesador, gráficas, memoria, discos, pantalla, batería,
controladores) y diagnóstico: memoria en un canal, pantalla por debajo de su frecuencia, controladores
antiguos, dispositivos con errores… Tras jugar, indica **qué limita tus juegos** (gráfica, procesador o
memoria). **Exportar informe…** guarda todo en un archivo de texto y lo copia al portapapeles.

### Historial
Todos los cambios con fecha y estado. Pasa el ratón sobre un cambio para ver el valor anterior y el
nuevo. **Deshacer** revierte uno; **Restaurar todo** los revierte todos (del más reciente al más
antiguo). Con administrador, **Crear punto de restauración** crea uno de Windows.

---

## 4. Seguridad: lo que el programa hace y no hace

**Siempre:** muestra el cambio exacto antes de hacerlo · guarda el valor anterior (y una copia `.reg` o
del archivo) · comprueba que el cambio se aplicó · si algo falla a medias, lo revierte solo · si el
programa se cierra de golpe mientras aplica algo, lo revierte al volver a abrirlo.

**Nunca:** desactiva Microsoft Defender, Windows Update, el firewall ni el control de cuentas · borra
archivos del sistema ni tuyos · toca servicios esenciales · cierra antivirus ni antitrampas · modifica
el proceso de un juego · aplica cambios sin preguntarte (salvo el modo gaming automático, si lo activas
tú, y solo con ajustes temporales) · se conecta a internet.

---

## 5. Preguntas frecuentes

**¿Cuánto mejorará mi equipo?** Depende del equipo; el programa no promete cifras. Usa la medición
antes/después y la comparación de partidas para verlo con datos reales.

**He aplicado algo y no me gusta.** Historial › Deshacer. Si el programa no abriera, Windows permite
volver a un punto de restauración desde Configuración › Sistema › Recuperación.

**Al deshacer me dice que el valor ha cambiado.** Otro programa (o tú) lo modificó después. Puedes
restaurar igualmente el valor original o dejarlo como está.

**¿Dónde guarda sus datos?** En `%LOCALAPPDATA%\OptimizadorPC`: historial (`journal.db`), copias de
seguridad (`backups`), registros (`logs`), partidas y mediciones.

**Voy a desinstalarlo.** Antes, si quieres dejar el equipo como estaba, usa Historial › Restaurar todo.
El desinstalador te lo recuerda y te pregunta si borrar tus datos.

---

## 6. Limitaciones conocidas

- Temperatura del procesador: no disponible (ver Panel).
- Temperatura y desgaste del disco: requieren administrador.
- FPS: solo con el juego en primer plano y si Windows permite leer los eventos de rendimiento (si no
  llegan datos jugando, abre el programa como administrador).
- «Último uso» de aplicaciones: solo si Windows lo registra (servicio SysMain y Prefetcher activos).
- Temperatura de gráficas AMD/Intel: no hay una forma pública y fiable de leerla.

---

PresentMon © Intel Corporation, licencia MIT (incluida en `tools\presentmon`).
