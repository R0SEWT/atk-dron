# Evaluación de vías de conexión — sprint 1

Objetivo: elegir, con mediciones propias, el software base por capa (video en vivo,
telemetría, control del sprint 2). Antecedentes y fuentes en
[`investigacion/2026-12-conexion-mini-se.md`](investigacion/2026-12-conexion-mini-se.md).

## Requisitos acordados

- Sprint 1: solo observar. El piloto vuela con el mando.
- Video en vivo en la ThinkPad con retardo aceptable de 1–3 s.
- Inferencia local en CPU / iGPU Intel; Colab para lo pesado y offline.
- Un solo teléfono: Pixel 9a con Android 17.
- Sprint 2: control asistido por virtual stick.

## Matriz

Estados: `pendiente`, `funciona`, `no funciona`. Toda celda medida lleva fecha en la bitácora.

| Vía | Estado | Latencia | Resolución / fps | Telemetría | Ruta a control | Esfuerzo | Mantenimiento | Licencia |
|---|---|---|---|---|---|---|---|---|
| T1 — scrcpy (espejo de DJI Fly) | funciona el espejo; falta la vista de cámara | — | 2424×1080 H.264 | solo en pantalla | ninguna | mínimo | scrcpy activo | Apache-2.0 |
| T2 — DJI Fly RTMP → MediaMTX | **funciona** — elegida para video | ≈0,45 s | 1920×1080 H.264, ~30 fps, con audio AAC | ninguna | ninguna | bajo | MediaMTX activo | MIT |
| T3 — FlightRecord → Open DroneLog | **funciona** | offline | ~10 Hz | completa, offline | ninguna | bajo | activo | AGPL-3.0 |
| T4a — drone-bridge (MSDK v4) | telemetría **funciona** — elegida para control; **video intermitente**, negro en la laptop | sin medir | cuadros negros a 28 fps | en vivo (ROS 2) | virtual stick | alto | 2 commits, 1 autor | MIT |
| T4b — WenuLink (MSDK v4) | pendiente | — | — | en vivo (MAVLink) | en desarrollo | alto | activo, 1 equipo | GPL-3.0 |
| Referencia — RosettaDrone | descartado como base | — | — | MAVLink | virtual stick | alto | parado desde 2025-01 | BSD-3 |

## Protocolo de pruebas en mesa

Condiciones comunes: dron sobre la mesa; **hélices retiradas** siempre que haya una app de
terceros conectada; laptop y teléfono en la misma red. El USB-C del Pixel lo ocupa el mando,
así que `adb` va por red.

Dos formas de tener `adb` por red:

- **Con Wi-Fi común**: depuración inalámbrica de Android (vincular con código).
- **Con el hotspot del propio Pixel** (probado): la depuración inalámbrica no se puede activar
  porque el teléfono no está en una Wi-Fi. Se conecta una vez por USB, se acepta el aviso
  marcando "Permitir siempre", y luego `adb tcpip 5555` y `adb connect <ip-del-teléfono>:5555`
  (la IP del teléfono es la puerta de enlace de la laptop). Dura hasta reiniciar el teléfono.

**Cortafuegos.** La laptop tiene `ufw` activo y descarta las conexiones entrantes del teléfono
(la app agota el tiempo a los 10 s). En vez de abrir puertos se usa el túnel inverso de `adb`,
que también funciona con `adb` por red: `adb reverse tcp:9090 tcp:9090` y
`adb reverse tcp:1935 tcp:1935`. En el teléfono la dirección de la laptop pasa a ser
`127.0.0.1`.

### T1 — scrcpy por Wi-Fi

1. En el Pixel: Opciones de desarrollador → Depuración inalámbrica → Vincular con código.
2. En la laptop: `adb pair <ip>:<puerto>` y luego `adb connect <ip>:<puerto>`.
3. Abrir DJI Fly con el dron enlazado y ejecutar `scrcpy --no-audio --max-fps 30`.
   El scrcpy de snap solo puede grabar (`--record`) dentro de la carpeta personal.
   Activar No molestar antes: el espejo muestra también las notificaciones.
4. Anotar: ¿imagen o pantalla negra?, resolución, fps y latencia.

### T2 — RTMP hacia MediaMTX

1. En la laptop: `docker run --rm --name mediamtx-atk --network=host bluenviron/mediamtx:1.23.0`
   (RTMP en el puerto 1935, RTSP en el 8554). Si hay cortafuegos, abrir el 1935 a la red local.
2. En DJI Fly: Transmisión → plataformas de streaming → RTMP, con
   `rtmp://127.0.0.1:1935/dron` (por el túnel de `adb`; ver Cortafuegos).
3. Leer el stream: `gst-launch-1.0 playbin uri=rtsp://localhost:8554/dron` o con OpenCV.
4. Anotar: ¿existe el menú con el Mini SE?, resolución, bitrate y latencia.

### T3 — telemetría offline

1. Copiar los logs: `adb pull /sdcard/Android/data/dji.go.v5/files/FlightRecord data/flightrecord/`.
2. Abrirlos con Open DroneLog (AppImage o Docker) y exportar CSV.
3. Anotar: versión del log, si descifra con la clave por defecto y qué campos trae.

Los logs contienen las coordenadas de despegue: se quedan en `data/`, que no se versiona.

### T4 — app MSDK v4 en el Pixel (compuerta)

Requiere una cuenta de desarrollador de DJI y una app key, que crea el dueño del dron.

1. Compilar `drone-bridge` en un contenedor Docker con el SDK de Android
   (`ghcr.io/cirruslabs/android-sdk:36`, `./gradlew :app:assembleDebug`); la app key va en
   `secrets.properties`, fuera del repo. Si no abriera en Android 17, bajar el `targetSdk` como
   hizo WenuLink; si aun así fallara, probar WenuLink.
2. En la laptop, en lugar de ROS 2:
   `uv run --with websockets python tools/rosbridge_probe.py --seconds 60`. Escucha en el 9090,
   cuenta lo que publica el teléfono, guarda el último cuadro de video y solo envía consultas
   de lectura. En la app, tocar la línea de estado y poner `127.0.0.1:9090`.
3. Comprobar, sin hélices y sin enviar comandos de vuelo: la app abre, registra el SDK, ve el
   dron, entrega telemetría y entrega video.
4. Anotar: qué hubo que cambiar para compilar y arrancar, latencia y estabilidad en 10 min.

### Cómo medir la latencia

La cámara del dron enfoca un reloj con milisegundos mostrado en la pantalla de la laptop. Con
el stream abierto al lado, una captura de pantalla muestra dos horas: la diferencia es el
retardo de extremo a extremo. Tres capturas por vía; se reporta la mediana.

Reloj en una terminal, sin instalar nada:

```bash
while :; do printf '\r%s' "$(date +%T.%3N)"; done
```

## Criterios de decisión

1. Funciona con Mini SE + Pixel 9a / Android 17 (eliminatorio).
2. Latencia dentro de 1–3 s para observar; por debajo de 300 ms para cerrar un lazo de control.
3. Da telemetría en vivo y una ruta a virtual stick para el sprint 2.
4. Esfuerzo de puesta en marcha y de mantenimiento ante cambios de Android.
5. Proyecto mantenido, con licencia compatible con un repo público.

## Decisión

Registrada en [`decisiones/0001-software-base.md`](decisiones/0001-software-base.md).

## Hipótesis de partida

- Video del día 1: RTMP → MediaMTX (el menú existe en el Mini SE: confirmado).
- Telemetría del sprint 1: FlightRecord → Open DroneLog.
- Base del sprint 2: `drone-bridge` o WenuLink según T4.
- QGroundControl entra solo si gana la vía MAVLink (WenuLink).

## Bitácora

| Fecha | Prueba | Resultado |
|---|---|---|
| 2026-12-23 | Investigación web | Matriz inicial e hipótesis; nada probado en hardware |
| 2026-12-23 | Teléfono | Pixel 9a, Android 17 (API 37), **páginas de 4 KB** (`getconf PAGE_SIZE` = 4096), DJI Fly 1.21.22 (targetSdk 34). El riesgo de las páginas de 16 KB no aplica a este teléfono hoy |
| 2026-12-23 | T3 | **Funciona.** Ruta confirmada en Android 17: `/sdcard/Android/data/dji.go.v5/files/FlightRecord`, legible con `adb pull`. 5 logs versión 14, producto `MiniSE`, descifrados con la clave incluida en Open DroneLog (Docker, `SYNC_LOGS_PATH` + `POST /api/sync`), 38,8 s en total. Telemetría a ~10 Hz: posición, altura, velocidades, actitud, gimbal, batería, enlace RC, **posición de los sticks** y modo de vuelo |
| 2026-12-23 | T1, sin dron | `adb` por red sobre el hotspot del Pixel funciona con `adb tcpip`. scrcpy entrega 2424×1080 H.264 y la pantalla de inicio de DJI Fly **no está bloqueada** para captura. Falta medir fps y latencia con la vista de cámara |
| 2026-12-23 | T4a, sin dron | `drone-bridge` (commit `84861f0`, MSDK 4.18, targetSdk 37) **compila sin cambios** en Docker (6 min, APK de 170 MB), se instala en el Pixel 9a con Android 17, **arranca sin fallos y registra el SDK de DJI** con una app key nueva: DJI sigue emitiendo claves para MSDK v4. Por el túnel de `adb` la app se conecta al escucha de la laptop, responde `system.ping` / `system.info` / `video.get` y publica `/phone/telemetria` a 2 Hz. Falta todo lo que depende del dron: enlace por el mando, telemetría real y video |
| 2026-12-23 | T4a, con dron | La app muestra `Conectado: DJI_MINI_SE`. `system.info`: firmware `01.02.0000`, con controlador de vuelo, gimbal, cámara, batería y mando. `/phone/telemetria` a 2 Hz con valores reales (batería, altura, satélites). Video: 7,6 fps por defecto (640 px) y **23,4 fps al pedir 30 fps y 1280×720**. Los cuadros salieron negros, pero la prueba fue de noche y sin luz (DJI Fly avisó "Entorno demasiado oscuro"): **no se puede distinguir entre oscuridad y fallo de decodificación**; hay que repetirla con luz. La app decodifica por hardware (`DJICodecManager` sobre un `TextureView`) y el registro muestra el decodificador recreándose 25 veces en ~1 minuto, lo que conviene vigilar |
| 2026-12-23 | T2, con dron | **Funciona.** DJI Fly 1.21.22 con el Mini SE sí muestra Ajustes → Trans. → "Plataformas de emisión en directo" → RTMP (dirección, clave opcional, 1080P/720P, alta calidad/fluido). Publicando a `rtmp://127.0.0.1:1935/dron` por el túnel de `adb`, MediaMTX recibe 2 pistas (H.264 High 1920×1080 + AAC) y por RTSP se decodifican ~30 cuadros por segundo. Latencia aún sin medir |
| 2026-12-23 | T1, con dron | La vista de cámara de DJI Fly no bloquea la captura. scrcpy por el hotspot dio 19 fps a 1280×570 sobre una pantalla casi estática. Cada ejecución del scrcpy de snap reinicia el servidor `adb` y tumba los túneles `adb reverse`: no se puede usar a la vez que T2 o T4 sin rehacerlos |
| 2026-12-23 | Latencia T2 | Cámara del dron apuntando a `tools/reloj.html`, con el stream WebRTC de MediaMTX en la misma página. Cuatro capturas: 0,49 · 0,43 · 0,43 · 0,50 s → **≈0,45 s**. El dígito de los milisegundos sale movido en el video, así que la precisión es de centésimas |
| 2026-12-23 | Video T4a, con luz | Con la cámara viendo la pantalla encendida (la misma escena que T2 mostraba bien), drone-bridge entregó 555 cuadros a 27,8 fps en 1920 px, **todos idénticos y negros**. Queda confirmado que el video de la app no funciona en este teléfono; no era solo la oscuridad |
| 2026-12-23 | Observación del piloto | Vio dos veces, en la pantalla de drone-bridge, un destello con la imagen que captaba la cámara. La app decodifica por momentos; lo que llega a la laptop en las mediciones fue siempre negro. No se pudo comprobar desde la laptop: `adb` ya estaba de vuelta en modo USB |
| 2026-12-23 | Red | `ufw` en la laptop bloquea las conexiones entrantes desde el teléfono; se resuelve con `adb reverse` sin tocar el cortafuegos |
| 2026-12-23 | T2, lado laptop | MediaMTX 1.23.0 en Docker recibe un H.264 720p sintético por RTMP y lo sirve por RTSP (publicado y leído con GStreamer). Falta la mitad del teléfono: confirmar el menú RTMP de DJI Fly con el Mini SE |
